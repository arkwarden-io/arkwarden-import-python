# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""The client: runs the binary as a child process and types what it writes.

Both clients, `Client` and `AsyncClient` (made per cloud in clients.py), build the
arguments from the options, run the binary, map its exit code to an `Outcome` and
read the document it wrote. Only exit code 2 raises (`CouldNotRun`).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Generic, TypedDict, TypeVar, cast

from arkwarden_import_types import DocumentError, VersionInfo, parse
from pydantic import ValidationError
from typing_extensions import Unpack

from .argv import build_argv
from .binary import find_binary
from .errors import CouldNotRun, InvalidOutput, UnexpectedExit, UnsupportedContract
from .options import DriftOptions, ExportOptions, ReportOptions, VerifyOptions
from .process import Raw, StderrCallback, run_async, run_sync
from .results import (
    EXIT_OUTCOMES,
    DiscoverResult,
    DriftResult,
    ExportResult,
    ImportResult,
    Outcome,
    ReportResult,
    Result,
    VerifyResult,
)

SUPPORTED_CONTRACTS: tuple[int, ...] = (1,)
"""The versions of the binary's contract this release of the client works with."""

DEFAULT_OUT = "infrastructure"


class ClientConfig(TypedDict, total=False):
    binary: str | os.PathLike[str]
    """The binary to run, instead of the one the installed package or PATH has."""
    env: Mapping[str, str]
    """Variables added to this process's environment for the binary (credentials come from the usual chain)."""
    cwd: str | os.PathLike[str]
    """The working directory of the commands; relative paths in options are relative to it."""
    on_stderr: StderrCallback
    """Called with each line of the binary's log as it arrives."""
    timeout: float
    """Seconds a command may take; it is stopped as Ctrl-C would stop it, then killed."""
    check_contract: bool
    """Ask the binary for its contract before the first command, and refuse one this client doesn't know (default True)."""


# exit codes each command may end with, besides the ones that raise
_ALLOWED: dict[str, frozenset[int]] = {
    "discover": frozenset({0, 1, 3, 130, 143}),
    "import": frozenset({0, 1, 3, 130, 143}),
    "drift": frozenset({0, 4, 5, 130, 143}),
    "verify": frozenset({0, 1, 130, 143}),
    "report": frozenset({0}),
    "export": frozenset({0, 130, 143}),
    "generic": frozenset({0, 1, 3, 4, 5, 130, 143}),
}


R = TypeVar("R", bound=Result)

_Stamp = tuple[int, int, int] | None


def _stamp(path: Path) -> _Stamp:
    """What tells whether a command wrote a file: the binary replaces what it writes, so a file it
    wrote is another one (or a changed one). None if there is no file."""
    try:
        info = path.stat()
    except OSError:
        return None
    return info.st_ino, info.st_mtime_ns, info.st_size


def _writes_nothing(options: Mapping[str, Any]) -> bool:
    """Whether the options ask `discover` or `import` only to check or to say something, and write no document."""
    return bool(options.get("check") or options.get("print_accounts"))


@dataclass
class _Call(Generic[R]):
    """What to run, and how to read what it did."""

    argv: list[str]
    finish: Callable[[Raw], R]


def _json(raw: Raw, argv: Sequence[str], what: str) -> Any:
    try:
        return json.loads(raw.stdout)
    except json.JSONDecodeError as err:
        raise InvalidOutput(
            f"{what}: stdout is not JSON ({err})",
            argv=argv,
            exit_code=raw.exit_code,
            stdout=raw.stdout,
            stderr=raw.stderr,
        ) from err


def _document(kind: str, data: Any, raw: Raw, argv: Sequence[str]) -> Any:
    try:
        return parse(kind, data)  # type: ignore[call-overload]
    except (DocumentError, ValidationError) as err:
        raise InvalidOutput(str(err), argv=argv, exit_code=raw.exit_code, stdout=raw.stdout, stderr=raw.stderr) from err


class _Core:
    """What the sync and async clients share: no I/O."""

    cloud: str | None = None

    def __init__(self, **config: Any) -> None:
        self._config = cast(ClientConfig, config)
        self._base = os.getcwd()  # a relative `binary` is relative to where the caller is, not to `cwd`
        self._checked = False
        self._version: VersionInfo | None = None

    # -- running
    def _binary(self) -> str:
        return find_binary(self.cloud, binary=self._config.get("binary"), env=self._env_for_lookup(), base=self._base)

    def _env_for_lookup(self) -> Mapping[str, str]:
        return {**os.environ, **self._config.get("env", {})}

    def _run_args(self) -> dict[str, Any]:
        return {
            "env": self._config.get("env"),
            "cwd": self._config.get("cwd"),
            "on_stderr": self._config.get("on_stderr"),
            "timeout": self._config.get("timeout"),
        }

    def _path(self, value: str | os.PathLike[str]) -> Path:
        base = Path(self._config["cwd"]) if "cwd" in self._config else Path.cwd()
        return base / value

    # -- reading
    def _check_exit(self, command: str, raw: Raw, argv: Sequence[str]) -> Outcome:
        if raw.exit_code == 2:
            raise CouldNotRun(
                "the command could not run",
                argv=argv,
                exit_code=2,
                stdout=raw.stdout,
                stderr=raw.stderr,
                document=self._partial_document(command, raw, argv),
            )
        if raw.exit_code not in _ALLOWED[command]:
            raise UnexpectedExit(
                f"`{' '.join(argv[:2])}` ended with a code it does not have",
                argv=argv,
                exit_code=raw.exit_code,
                stdout=raw.stdout,
                stderr=raw.stderr,
            )
        return EXIT_OUTCOMES[raw.exit_code]

    def _partial_document(self, command: str, raw: Raw, argv: Sequence[str]) -> Any:
        """Exit 2 of `drift` and `verify` is also a command that checked the roots it could and wrote their document."""
        if command not in ("drift", "verify") or not raw.stdout.strip():
            return None
        try:
            return _document(command, _json(raw, argv, command), raw, argv)
        except InvalidOutput:
            return None

    def _common(self, command: str, raw: Raw, argv: Sequence[str]) -> dict[str, Any]:
        return {
            "outcome": self._check_exit(command, raw, argv),
            "exit_code": raw.exit_code,
            "argv": tuple(argv),
            "stdout": raw.stdout,
            "stderr": raw.stderr,
        }

    def _verify_version(self, raw: Raw, argv: Sequence[str]) -> VersionInfo:
        if raw.exit_code != 0:
            raise CouldNotRun(
                "`version --format json` failed",
                argv=argv,
                exit_code=raw.exit_code,
                stdout=raw.stdout,
                stderr=raw.stderr,
            )
        try:
            info = VersionInfo.model_validate(json.loads(raw.stdout))
        except (json.JSONDecodeError, ValidationError) as err:
            raise InvalidOutput(
                "the binary does not print a version document: is it an arkwarden-import binary?",
                argv=argv,
                exit_code=raw.exit_code,
                stdout=raw.stdout,
                stderr=raw.stderr,
            ) from err
        if info.contract not in SUPPORTED_CONTRACTS:
            raise UnsupportedContract(self._binary(), info.contract, SUPPORTED_CONTRACTS)
        return info

    # -- planning: the arguments of each command, and how to read what it wrote
    def _plan_generic(self, argv: list[str]) -> _Call[Result]:
        def finish(raw: Raw) -> Result:
            return Result(**self._common("generic", raw, argv))

        return _Call(argv, finish)

    def _plan_import(self, cloud: str, options: Mapping[str, Any]) -> _Call[ImportResult]:
        argv = build_argv(f"import {cloud}", {**options, "format": "json"})
        path = self._path(options.get("out", DEFAULT_OUT)) / "_reports" / "report.json"
        before = _stamp(path)

        def finish(raw: Raw) -> ImportResult:
            common = self._common("import", raw, argv)
            report = None
            if _writes_nothing(options):
                pass  # stdout is not a report, and a report file is an earlier run's
            elif raw.stdout.strip():
                report = _document("report", _json(raw, argv, "import"), raw, argv)
            elif common["outcome"] is not Outcome.INTERRUPTED:
                report = self._report_file(path, before, raw, argv)
            return ImportResult(**common, report=report)

        return _Call(argv, finish)

    def _report_file(self, path: Path, before: _Stamp, raw: Raw, argv: Sequence[str]) -> Any:
        """The report file, only if this run wrote it: one left by an earlier run, or committed
        to the repository, is not this run's result."""
        cause: OSError | None = None
        if _stamp(path) not in (None, before):
            try:
                return _document("report", path.read_text(encoding="utf-8"), raw, argv)
            except OSError as err:
                cause = err
        raise InvalidOutput(
            f"no report on stdout and none written by this run at {path}",
            argv=argv,
            exit_code=raw.exit_code,
            stdout=raw.stdout,
            stderr=raw.stderr,
        ) from cause

    def _plan_discover(self, cloud: str, options: Mapping[str, Any]) -> _Call[DiscoverResult]:
        argv = build_argv(f"discover {cloud}", {"pick": False, **options, "format": "json"})
        path = self._path(options.get("selection", "selection.yaml"))
        before = _stamp(path)

        def finish(raw: Raw) -> DiscoverResult:
            common = self._common("discover", raw, argv)
            silent = _writes_nothing(options)
            summary = _json(raw, argv, "discover") if raw.stdout.strip() and not silent else None
            selection = None
            written = not silent and _stamp(path) not in (None, before)
            if common["outcome"] is not Outcome.INTERRUPTED and written and path.is_file():
                selection = _document("selection", path.read_text(encoding="utf-8"), raw, argv)
            return DiscoverResult(
                **common, summary=summary, selection_path=path if selection else None, selection=selection
            )

        return _Call(argv, finish)

    def _plan_drift(self, options: Mapping[str, Any]) -> _Call[DriftResult]:
        argv = build_argv("drift", {**options, "format": "json"})

        def finish(raw: Raw) -> DriftResult:
            common = self._common("drift", raw, argv)
            drift = _document("drift", _json(raw, argv, "drift"), raw, argv) if raw.stdout.strip() else None
            if drift is None and common["outcome"] is not Outcome.INTERRUPTED:
                raise InvalidOutput(
                    "drift wrote no document on stdout",
                    argv=argv,
                    exit_code=raw.exit_code,
                    stdout=raw.stdout,
                    stderr=raw.stderr,
                )
            return DriftResult(**common, drift=drift)

        return _Call(argv, finish)

    def _plan_verify(self, options: Mapping[str, Any]) -> _Call[VerifyResult]:
        argv = build_argv("verify", {**options, "format": "json"})

        def finish(raw: Raw) -> VerifyResult:
            common = self._common("verify", raw, argv)
            roots = _document("verify", _json(raw, argv, "verify"), raw, argv) if raw.stdout.strip() else None
            if roots is None and common["outcome"] is not Outcome.INTERRUPTED:
                raise InvalidOutput(
                    "verify wrote no document on stdout",
                    argv=argv,
                    exit_code=raw.exit_code,
                    stdout=raw.stdout,
                    stderr=raw.stderr,
                )
            return VerifyResult(**common, roots=roots)

        return _Call(argv, finish)

    def _plan_report(self, options: Mapping[str, Any]) -> _Call[ReportResult]:
        argv = build_argv("report", {**options, "format": "json"})

        def finish(raw: Raw) -> ReportResult:
            common = self._common("report", raw, argv)
            return ReportResult(**common, report=_document("report", _json(raw, argv, "report"), raw, argv))

        return _Call(argv, finish)

    def _plan_export(self, options: Mapping[str, Any]) -> _Call[ExportResult]:
        schema = str(options.get("schema", "inventory"))
        argv = build_argv("export", {**options, "schema": schema})

        def finish(raw: Raw) -> ExportResult:
            common = self._common("export", raw, argv)
            return ExportResult(
                **common, kind=schema, document=_document(schema, _json(raw, argv, "export"), raw, argv)
            )

        return _Call(argv, finish)


class BaseClient(_Core):
    """Runs ArkWarden Import, waiting for each command. Make one with `Client(cloud)`."""

    def __init__(self, **config: Any) -> None:
        super().__init__(**config)

    def _execute(self, call: _Call[R]) -> R:
        binary = self._binary()
        self._ensure(binary)
        return call.finish(run_sync(binary, call.argv, **self._run_args()))

    def _ensure(self, binary: str) -> None:
        if self._config.get("check_contract", True) and not self._checked:
            self._version = self._read_version(binary)
            self._checked = True

    def _read_version(self, binary: str) -> VersionInfo:
        argv = ["version", "--format", "json"]
        return self._verify_version(run_sync(binary, argv, **{**self._run_args(), "on_stderr": None}), argv)

    def version(self) -> VersionInfo:
        """What the binary says about itself. Raises UnsupportedContract for a contract this client doesn't know."""
        if self._version is None:
            self._version = self._read_version(self._binary())
            self._checked = True
        return self._version

    def run(self, args: Sequence[str]) -> Result:
        """Run the binary with these arguments and return the outcome and the raw output."""
        return self._execute(self._plan_generic(list(args)))

    def command(self, path: str, **options: Any) -> Result:
        """Run any command of the contract, such as `client.command("discover aws", regions=["eu-west-2"])`."""
        return self._execute(self._plan_generic(build_argv(path, options)))

    def _discover(self, cloud: str, options: Mapping[str, Any]) -> DiscoverResult:
        return self._execute(self._plan_discover(cloud, options))

    def _import(self, cloud: str, options: Mapping[str, Any]) -> ImportResult:
        return self._execute(self._plan_import(cloud, options))

    def drift(self, **options: Unpack[DriftOptions]) -> DriftResult:
        """Run `arkwarden-import drift` and read drift.json."""
        return self._execute(self._plan_drift(options))

    def verify(self, **options: Unpack[VerifyOptions]) -> VerifyResult:
        """Run `arkwarden-import verify`: the checks of the verification gate for each root."""
        return self._execute(self._plan_verify(options))

    def report(self, **options: Unpack[ReportOptions]) -> ReportResult:
        """Read the report of an import's output directory (`out=`)."""
        return self._execute(self._plan_report(options))

    def export(self, **options: Unpack[ExportOptions]) -> ExportResult:
        """Run `arkwarden-import export` (`schema=` says which document; inventory by default) and return it, typed."""
        return self._execute(self._plan_export(options))


class AsyncBaseClient(_Core):
    """The same, for asyncio: every command is awaited, and cancelling it stops the binary."""

    def __init__(self, **config: Any) -> None:
        super().__init__(**config)

    async def _execute(self, call: _Call[R]) -> R:
        binary = self._binary()
        await self._ensure(binary)
        return call.finish(await run_async(binary, call.argv, **self._run_args()))

    async def _ensure(self, binary: str) -> None:
        if self._config.get("check_contract", True) and not self._checked:
            self._version = await self._read_version(binary)
            self._checked = True

    async def _read_version(self, binary: str) -> VersionInfo:
        argv = ["version", "--format", "json"]
        return self._verify_version(await run_async(binary, argv, **{**self._run_args(), "on_stderr": None}), argv)

    async def version(self) -> VersionInfo:
        if self._version is None:
            self._version = await self._read_version(self._binary())
            self._checked = True
        return self._version

    async def run(self, args: Sequence[str]) -> Result:
        return await self._execute(self._plan_generic(list(args)))

    async def command(self, path: str, **options: Any) -> Result:
        return await self._execute(self._plan_generic(build_argv(path, options)))

    async def _discover(self, cloud: str, options: Mapping[str, Any]) -> DiscoverResult:
        return await self._execute(self._plan_discover(cloud, options))

    async def _import(self, cloud: str, options: Mapping[str, Any]) -> ImportResult:
        return await self._execute(self._plan_import(cloud, options))

    async def drift(self, **options: Unpack[DriftOptions]) -> DriftResult:
        return await self._execute(self._plan_drift(options))

    async def verify(self, **options: Unpack[VerifyOptions]) -> VerifyResult:
        return await self._execute(self._plan_verify(options))

    async def report(self, **options: Unpack[ReportOptions]) -> ReportResult:
        return await self._execute(self._plan_report(options))

    async def export(self, **options: Unpack[ExportOptions]) -> ExportResult:
        return await self._execute(self._plan_export(options))
