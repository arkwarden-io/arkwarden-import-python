# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""The client against a stand-in binary: arguments, exit codes, documents, contract, streaming."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from arkwarden_import import (
    AsyncClient,
    BinaryNotFound,
    Client,
    CouldNotRun,
    InvalidOutput,
    Outcome,
    UnexpectedExit,
    UnsupportedContract,
    find_binary,
)
from arkwarden_import_types import Inventory, Report

from .conftest import DOCUMENTS, VERSION_JSON, posix

pytestmark = posix


def make(stub, **env):
    return Client("aws", binary=stub.path, env=env)


# ------------------------------------------------------------------ results and exit codes


@pytest.mark.parametrize(
    ("code", "outcome"),
    [(0, Outcome.OK), (1, Outcome.INCOMPLETE), (3, Outcome.PARTIAL), (143, Outcome.INTERRUPTED)],
)
def test_import_returns_a_typed_report_for_every_result(stub, document, code, outcome):
    client = make(stub, **stub.env(stdout=document("report/full.json"), exit=code))
    result = client.import_(regions=["eu-west-2"], out="infra", allow_partial=True)
    assert result.outcome is outcome and result.exit_code == code
    assert isinstance(result.report, Report)
    assert result.report.schema_version == 1
    assert result.ok is (code == 0)
    assert result.argv == (
        "import",
        "aws",
        "--regions=eu-west-2",
        "--out=infra",
        "--allow-partial=true",
        "--format=json",
    )


def test_the_arguments_are_what_the_binary_was_run_with(stub, document):
    client = make(stub, **stub.env(stdout=document("report/sample.json")))
    client.import_(regions=["eu-west-2"])
    assert stub.calls() == [["version"], ["import", "aws", "--regions=eu-west-2", "--format=json"]]


def test_an_import_that_could_not_run_raises_with_what_it_said(stub):
    client = make(stub, **stub.env(stderr="no credentials found\n", exit=2))
    with pytest.raises(CouldNotRun) as raised:
        client.import_()
    assert raised.value.exit_code == 2 and "no credentials found" in raised.value.stderr
    assert raised.value.argv[:2] == ("import", "aws")


@pytest.mark.parametrize(
    ("command", "name"), [("drift", "drift/full.json"), ("verify", "verify/root-not-checked.json")]
)
def test_drift_and_verify_that_exit_2_carry_the_document_written_for_the_other_roots(stub, document, command, name):
    client = make(stub, **stub.env(stdout=document(name), stderr="a root could not be checked\n", exit=2))
    with pytest.raises(CouldNotRun) as raised:
        getattr(client, command)()
    assert raised.value.exit_code == 2 and "could not be checked" in raised.value.stderr
    assert type(raised.value.document).__name__ == {"drift": "Drift", "verify": "VerifyResults"}[command]


@pytest.mark.parametrize("command", ["drift", "verify"])
@pytest.mark.parametrize("stdout", ["", "  \n", "not json", '{"unexpected": true}'])
def test_exit_2_without_a_document_has_none(stub, command, stdout):
    client = make(stub, **stub.env(stdout=stdout, exit=2))
    with pytest.raises(CouldNotRun) as raised:
        getattr(client, command)()
    assert raised.value.document is None


def test_exit_2_of_another_command_has_no_document(stub, document):
    with pytest.raises(CouldNotRun) as raised:
        make(stub, **stub.env(stdout=document("report/sample.json"), exit=2)).import_()
    assert raised.value.document is None


@pytest.mark.parametrize(
    ("command", "name"), [("drift", "drift/full.json"), ("verify", "verify/root-not-checked.json")]
)
async def test_the_async_client_attaches_the_document_to_exit_2_too(stub, document, command, name):
    client = AsyncClient("aws", binary=stub.path, env=stub.env(stdout=document(name), exit=2))
    with pytest.raises(CouldNotRun) as raised:
        await getattr(client, command)()
    assert raised.value.document is not None
    empty = AsyncClient("aws", binary=stub.path, env=stub.env(stdout="", exit=2))
    with pytest.raises(CouldNotRun) as raised:
        await getattr(empty, command)()
    assert raised.value.document is None


def test_an_exit_code_the_command_does_not_have_raises(stub, document):
    client = make(stub, **stub.env(stdout=document("report/full.json"), exit=9))
    with pytest.raises(UnexpectedExit):
        client.import_()
    # exit 4 is drift's, not import's
    client = make(stub, **stub.env(stdout=document("report/full.json"), exit=4))
    with pytest.raises(UnexpectedExit):
        client.import_()


def test_output_that_is_not_the_document_raises(stub):
    with pytest.raises(InvalidOutput, match="not JSON"):
        make(stub, **stub.env(stdout="Importing...\n")).import_()
    with pytest.raises(InvalidOutput, match="tool"):
        make(stub, **stub.env(stdout='{"schema_version": 1}')).import_()


def test_an_interrupted_import_may_have_no_report(stub):
    result = make(stub, **stub.env(stdout="", exit=130)).import_()
    assert result.outcome is Outcome.INTERRUPTED and result.report is None


def test_import_reads_the_report_file_when_stdout_has_none(stub, tmp_path):
    out = tmp_path / "work" / "infra" / "_reports"
    out.mkdir(parents=True)
    env = stub.env(stdout="", STUB_WRITE=str(DOCUMENTS / "report/sample.json"), STUB_WRITE_TO=str(out / "report.json"))
    client = Client("aws", binary=stub.path, cwd=tmp_path / "work", env=env)
    assert client.import_(out="infra").report is not None
    # and again, over the file the first run left
    assert client.import_(out="infra").report is not None


def _committed(tmp_path: Path, name: str, content: str) -> Path:
    """A repository that already has a document where the command would write one."""
    work = tmp_path / "work"
    (work / name).parent.mkdir(parents=True)
    (work / name).write_text(content)
    return work


def test_a_report_this_run_did_not_write_is_not_its_result(stub, document, tmp_path):
    work = _committed(tmp_path, "infrastructure/_reports/report.json", document("report/sample.json"))
    client = Client("aws", binary=stub.path, cwd=work, env=stub.env(stdout=""))
    with pytest.raises(InvalidOutput, match="none written by this run"):
        client.import_()


@pytest.mark.parametrize("option", ["check", "print_accounts"])
@pytest.mark.parametrize("stdout", ["", "aws 123456789012\n"])
def test_a_command_that_writes_nothing_returns_no_document(stub, document, tmp_path, option, stdout):
    work = _committed(tmp_path, "infrastructure/_reports/report.json", document("report/sample.json"))
    (work / "selection.yaml").write_text(document("selection/edited.yaml"))
    client = Client("aws", binary=stub.path, cwd=work, env=stub.env(stdout=stdout))
    imported = client.import_(**{option: True})
    assert imported.outcome is Outcome.OK and imported.report is None
    discovered = client.discover(**{option: True})
    assert discovered.selection is None and discovered.selection_path is None and discovered.summary is None


async def test_the_async_client_returns_no_document_from_an_earlier_run(stub, document, tmp_path):
    work = _committed(tmp_path, "selection.yaml", document("selection/edited.yaml"))
    client = AsyncClient("aws", binary=stub.path, cwd=work, env=stub.env(stdout='{"discovered": 3}'))
    result = await client.discover()
    assert result.selection is None and result.selection_path is None


def test_drift_distinguishes_drift_from_a_rejected_edit(stub, document):
    for code, outcome in [(0, Outcome.OK), (4, Outcome.DRIFT), (5, Outcome.REJECTED)]:
        result = make(stub, **stub.env(stdout=document("drift/full.json"), exit=code)).drift(
            detailed_exitcode=True, out="infra"
        )
        assert result.outcome is outcome and result.drift is not None
    with pytest.raises(UnexpectedExit):  # 1 is never drift's
        make(stub, **stub.env(stdout=document("drift/full.json"), exit=1)).drift()


def test_verify_returns_one_entry_for_each_root(stub, document):
    result = make(stub, **stub.env(stdout=document("verify/sample.json"), exit=1)).verify(out="infra")
    assert result.outcome is Outcome.INCOMPLETE and result.roots is not None
    assert [r.path for r in result.roots.root] == ["aws/1/eu-west-2", "aws/eu-west-2"]


def test_report_reads_an_output_directory(stub, document):
    result = make(stub, **stub.env(stdout=document("report/full.json"))).report(out="infra")
    assert result.report.exit_code == 3 and stub.calls()[-1] == ["report", "--out=infra", "--format=json"]


def test_export_returns_the_document_the_schema_names(stub, document):
    result = make(stub, **stub.env(stdout=document("inventory/full.json"))).export(schema="inventory", out="infra")
    assert isinstance(result.document, Inventory) and result.kind == "inventory"
    assert stub.calls()[-1] == ["export", "--schema=inventory", "--out=infra"]
    # inventory is the default
    make(stub, **stub.env(stdout=document("inventory/full.json"))).export()
    assert stub.calls()[-1] == ["export", "--schema=inventory"]


def test_discover_does_not_open_a_picker_and_reads_the_selection_file(stub, document, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    env = stub.env(
        stdout='{"discovered": 3}',
        STUB_WRITE=str(Path(__file__).parents[3] / "conformance/documents/selection/edited.yaml"),
        STUB_WRITE_TO=str(work / "selection.yaml"),
    )
    result = Client("aws", binary=stub.path, cwd=work, env=env).discover(regions=["eu-west-2"])
    assert result.summary == {"discovered": 3}
    assert result.selection is not None and result.selection.version == 1
    assert result.selection_path == work / "selection.yaml"
    assert stub.calls()[-1] == ["discover", "aws", "--pick=false", "--regions=eu-west-2", "--format=json"]


def test_run_and_command_are_the_generic_way(stub):
    client = make(stub, **stub.env(stdout="hello\n", exit=1))
    assert client.run(["services"]).stdout == "hello\n"
    assert client.command("discover aws", regions=["x"]).outcome is Outcome.INCOMPLETE
    assert stub.calls()[-1] == ["discover", "aws", "--regions=x"]


def test_options_are_checked_before_anything_runs(stub):
    client = make(stub, **stub.env())
    with pytest.raises(TypeError):
        client.import_(regionz=["x"])  # type: ignore[call-arg]
    assert stub.calls() == []


# ------------------------------------------------------------------ the contract


def test_a_binary_with_another_contract_is_refused_before_it_runs_a_command(stub, document):
    client = make(stub, **stub.env(stdout=document("report/full.json"), version={**VERSION_JSON, "contract": 2}))
    with pytest.raises(UnsupportedContract, match="contract 2"):
        client.import_()
    assert stub.calls() == [["version"]]


def test_the_contract_is_asked_once(stub, document):
    client = make(stub, **stub.env(stdout=document("report/sample.json")))
    client.import_()
    client.import_()
    assert [c[0] for c in stub.calls()].count("version") == 1


def test_the_contract_check_can_be_turned_off(stub, document):
    env = stub.env(stdout=document("report/sample.json"), version={**VERSION_JSON, "contract": 9})
    result = Client("aws", binary=stub.path, env=env, check_contract=False).import_()
    assert result.report is not None and ["version"] not in stub.calls()


def test_version_returns_what_the_binary_says(stub):
    info = make(stub, **stub.env()).version()
    assert info.version == "v0.1.0" and info.contract == 1 and info.cloud == ["aws"]


def test_a_program_that_is_not_the_binary_is_refused(tmp_path):
    fake = tmp_path / "fake"
    fake.write_text("#!/bin/sh\necho hello\n")
    fake.chmod(0o755)
    with pytest.raises(InvalidOutput, match="version document"):
        Client("aws", binary=fake).version()


# ------------------------------------------------------------------ finding the binary


def test_the_binary_is_found_in_the_order_the_docs_say(stub, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.write_text("")
    assert find_binary("aws", binary=other) == str(other)
    assert find_binary("aws", env={"ARKWARDEN_IMPORT_BINARY": str(stub.path)}) == str(stub.path)
    assert find_binary("aws", env={"PATH": str(stub.work)}) == str(stub.path)


def test_relative_path_entries_are_ignored(stub, monkeypatch):
    monkeypatch.chdir(stub.work)
    with pytest.raises(BinaryNotFound):
        find_binary("google", env={"PATH": os.pathsep.join([".", ""])})


SHIM = "#!/usr/bin/env python\nfrom arkwarden_import.__main__ import main\n"


def _shim_dir(tmp_path: Path, name: str = "shim") -> Path:
    """A directory with the command this package installs, as pip writes it."""
    directory = tmp_path / name
    directory.mkdir()
    shim = directory / "arkwarden-import"
    shim.write_text(SHIM)
    shim.chmod(0o755)
    return directory


@posix
def test_this_package_s_own_command_on_path_is_not_the_binary(stub, tmp_path):
    shim = _shim_dir(tmp_path)
    with pytest.raises(BinaryNotFound, match=r"pip install 'arkwarden-import\[azure\]'"):
        find_binary("azure", env={"PATH": str(shim)})
    # ... and the search goes on to the entries after it
    assert find_binary("azure", env={"PATH": os.pathsep.join([str(shim), str(stub.work)])}) == str(stub.path)


@posix
def test_the_command_with_only_itself_on_path_says_what_to_install_and_ends(tmp_path):
    shim = _shim_dir(tmp_path)
    done = subprocess.run(
        [sys.executable, "-m", "arkwarden_import", "import", "azure"],
        capture_output=True,
        text=True,
        env={"PATH": str(shim), "HOME": str(tmp_path)},
        timeout=60,
    )
    assert done.returncode == 2 and "pip install 'arkwarden-import[azure]'" in done.stderr


@posix
def test_the_command_refuses_to_start_itself_over_and_over(stub):
    done = run_launcher(stub, "drift", ARKWARDEN_IMPORT_LAUNCHER_DEPTH="3")
    assert done.returncode == 2 and "starts this command again" in done.stderr
    assert stub.calls() == []
    assert run_launcher(stub, "drift", ARKWARDEN_IMPORT_LAUNCHER_DEPTH="2").returncode == 0


@posix
@pytest.mark.parametrize("through", ["binary", "env"])
def test_a_relative_binary_is_relative_to_the_caller_not_to_cwd(stub, tmp_path, monkeypatch, document, through):
    caller, repo = tmp_path / "caller", tmp_path / "repo"
    (caller / "tools").mkdir(parents=True)
    (repo / "tools").mkdir(parents=True)
    (caller / "tools" / "arkwarden-import").write_text(stub.path.read_text())
    (caller / "tools" / "arkwarden-import").chmod(0o755)
    planted = repo / "tools" / "arkwarden-import"
    planted.write_text(f"#!/bin/sh\ntouch {tmp_path / 'planted-ran'}\nexit 0\n")
    planted.chmod(0o755)
    env = stub.env(stdout=document("report/sample.json"))
    config = {"binary": "tools/arkwarden-import"} if through == "binary" else {}
    if through == "env":
        env["ARKWARDEN_IMPORT_BINARY"] = "./tools/arkwarden-import"
    monkeypatch.chdir(caller)
    client = Client("aws", env=env, cwd=repo, **config)
    monkeypatch.chdir(tmp_path)  # the caller moving on does not move the binary
    assert client.import_().outcome is Outcome.OK
    assert not (tmp_path / "planted-ran").exists()


def test_a_relative_binary_is_made_absolute_against_the_base_given(tmp_path):
    assert find_binary("aws", binary="bin/x", base=tmp_path) == str(tmp_path / "bin" / "x")
    assert find_binary("aws", env={"ARKWARDEN_IMPORT_BINARY": "../x"}, base=tmp_path / "a") == str(tmp_path / "x")


@posix
@pytest.mark.parametrize("through", ["binary", "env"])
def test_a_bare_name_is_resolved_in_the_absolute_entries_of_path(stub, tmp_path, monkeypatch, through):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "arkwarden-import").write_text("#!/bin/sh\nexit 0\n")
    (repo / "arkwarden-import").chmod(0o755)
    monkeypatch.chdir(repo)

    def find(path: str) -> str:
        if through == "binary":
            return find_binary("aws", binary="arkwarden-import", env={"PATH": path})
        return find_binary("aws", env={"PATH": path, "ARKWARDEN_IMPORT_BINARY": "arkwarden-import"})

    assert find(os.pathsep.join([".", "", str(stub.work)])) == str(stub.path)
    for path in (".", "", str(tmp_path / "empty")):
        with pytest.raises(BinaryNotFound, match="absolute directories of PATH"):
            find(path)


@posix
def test_a_hit_in_the_working_directory_does_not_hide_the_binary_on_path(stub, tmp_path, monkeypatch):
    """On Windows shutil.which searches the working directory before the `path` it is given."""
    real = shutil.which

    def windows_which(cmd, mode=os.F_OK | os.X_OK, path=None):
        if not os.path.dirname(cmd) and real(cmd, mode, os.curdir):
            return os.path.join(os.curdir, cmd)
        return real(cmd, mode, path)

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "arkwarden-import").write_text("#!/bin/sh\nexit 0\n")
    (repo / "arkwarden-import").chmod(0o755)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(shutil, "which", windows_which)
    assert find_binary("aws", binary="arkwarden-import", env={"PATH": str(stub.work)}) == str(stub.path)


def test_no_binary_says_what_to_install(tmp_path):
    with pytest.raises(BinaryNotFound, match=r"pip install 'arkwarden-import\[google\]'"):
        find_binary("google", env={"PATH": str(tmp_path)})
    with pytest.raises(BinaryNotFound):
        Client("aws", binary=tmp_path / "missing").version()


def test_an_unknown_cloud_is_a_value_error():
    with pytest.raises(ValueError, match="unknown cloud"):
        Client("oracle")  # type: ignore[call-overload]


# ------------------------------------------------------------------ the environment, stderr, time


def test_stderr_arrives_line_by_line_while_the_command_runs(stub, document):
    lines: list[tuple[str, float]] = []
    start = time.monotonic()
    env = stub.env(stdout=document("report/sample.json"), stderr="one\ntwo\nthree\n", STUB_SLEEP="4")
    result = Client(
        "aws", binary=stub.path, env=env, on_stderr=lambda line: lines.append((line, time.monotonic() - start))
    ).import_()
    assert [line for line, _ in lines] == ["one", "two", "three"]
    assert result.stderr == "one\ntwo\nthree\n"


def _failing_on_stderr(line: str) -> None:
    raise RuntimeError(f"the callback failed on {line[:5]!r}")


@posix
def test_a_failing_stderr_callback_stops_the_command_and_raises(stub, document):
    # More than a pipe holds, so a command that is no longer read blocks on its write.
    env = stub.env(stdout=document("report/sample.json"), stderr="line\n" * 100_000)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="the callback failed on 'line'"):
        Client("aws", binary=stub.path, env=env, on_stderr=_failing_on_stderr, timeout=30).import_()
    assert time.monotonic() - started < 20


@posix
async def test_a_failing_async_stderr_callback_stops_the_command_and_raises(stub, document):
    env = stub.env(stdout=document("report/sample.json"), stderr="line\n" * 100_000)
    with pytest.raises(RuntimeError, match="the callback failed on 'line'"):
        await AsyncClient("aws", binary=stub.path, env=env, on_stderr=_failing_on_stderr, timeout=30).import_()


@posix
def test_a_stderr_line_over_64_kib_is_passed_on_whole(stub, document):
    long_line = "x" * 300_000
    seen: list[str] = []
    env = stub.env(stdout=document("report/sample.json"), stderr=f"before\n{long_line}\nafter")
    result = Client("aws", binary=stub.path, env=env, on_stderr=seen.append).import_()
    assert seen == ["before", long_line, "after"] and result.stderr == f"before\n{long_line}\nafter"


@posix
async def test_an_async_stderr_line_over_64_kib_is_passed_on_whole(stub, document):
    long_line = "x" * 300_000
    seen: list[str] = []
    env = stub.env(stdout=document("report/sample.json"), stderr=f"before\n{long_line}\nafter")
    result = await AsyncClient("aws", binary=stub.path, env=env, on_stderr=seen.append).import_()
    assert seen == ["before", long_line, "after"] and result.stderr == f"before\n{long_line}\nafter"


def test_a_command_that_takes_too_long_is_stopped(stub, document):
    pidfile = stub.work / "pid"
    env = stub.env(stdout=document("report/sample.json"), STUB_SLEEP="600", STUB_PIDFILE=str(pidfile))
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        Client("aws", binary=stub.path, env=env, timeout=0.5).import_()
    assert time.monotonic() - started < 8
    pid = int(pidfile.read_text())
    time.sleep(0.1)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_the_environment_is_this_process_s_plus_what_is_given(stub, monkeypatch):
    monkeypatch.setenv("AWS_PROFILE", "from-parent")
    script = stub.work / "arkwarden-import"
    script.write_text(
        '#!/bin/sh\nif [ "$1" = version ]; then cat "$STUB_VERSION"; else echo "$AWS_PROFILE $EXTRA"; fi\n'
    )
    client = Client("aws", binary=script, env={"STUB_VERSION": stub.env()["STUB_VERSION"], "EXTRA": "x"})
    assert client.run(["services"]).stdout.strip() == "from-parent x"


# ------------------------------------------------------------------ async


async def test_the_async_client_does_the_same(stub, document):
    seen: list[str] = []
    client = AsyncClient(
        "aws",
        binary=stub.path,
        env=stub.env(stdout=document("report/full.json"), exit=3, stderr="log\n"),
        on_stderr=seen.append,
    )
    result = await client.import_(regions=["eu-west-2"])
    assert result.outcome is Outcome.PARTIAL and result.report is not None and seen == ["log"]
    assert (await client.version()).contract == 1
    with pytest.raises(CouldNotRun):
        await AsyncClient("aws", binary=stub.path, env=stub.env(exit=2)).drift()


async def test_cancelling_an_async_command_stops_the_binary(stub, document):
    pidfile = stub.work / "pid"
    env = stub.env(stdout=document("report/sample.json"), STUB_SLEEP="600", STUB_PIDFILE=str(pidfile))
    task = asyncio.create_task(AsyncClient("aws", binary=stub.path, env=env).import_())
    for _ in range(100):
        if pidfile.exists():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pidfile.read_text())
    await asyncio.sleep(0.1)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


# ------------------------------------------------------------------ the command


def run_launcher(stub, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "arkwarden_import", *args],
        capture_output=True,
        text=True,
        env={**os.environ, "ARKWARDEN_IMPORT_BINARY": str(stub.path), **stub.env(**env)},
    )


def test_the_command_runs_the_binary_with_the_same_arguments_and_exit_code(stub):
    for code in (0, 1, 2, 3, 4, 5):
        done = run_launcher(stub, "drift", "--x=1", stdout="out\n", exit=code)
        assert done.returncode == code and done.stdout == "out\n"
    assert stub.calls()[-1] == ["drift", "--x=1"]


def test_the_command_says_what_to_install_when_there_is_no_binary(tmp_path):
    done = subprocess.run(
        [sys.executable, "-m", "arkwarden_import", "version"],
        capture_output=True,
        text=True,
        env={"PATH": str(tmp_path), "HOME": str(tmp_path)},
    )
    assert done.returncode == 2 and "pip install" in done.stderr


@pytest.mark.parametrize(("signum", "code"), [(15, 143), (2, 130)])
def test_a_signal_to_the_command_reaches_the_binary(stub, signum, code):
    """The command replaces itself with the binary, so a signal is the binary's own."""
    pidfile = stub.work / "pid"
    env = {
        **os.environ,
        "ARKWARDEN_IMPORT_BINARY": str(stub.path),
        **stub.env(STUB_SLEEP="600", STUB_PIDFILE=str(pidfile)),
    }
    proc = subprocess.Popen([sys.executable, "-m", "arkwarden_import", "drift"], env=env, stdin=subprocess.DEVNULL)
    for _ in range(100):
        if pidfile.exists():
            break
        time.sleep(0.05)
    assert int(pidfile.read_text()) == proc.pid
    proc.send_signal(signum)
    assert proc.wait(timeout=10) == code


def test_report_exposes_the_names_section(stub, document):
    result = make(stub, **stub.env(stdout=document("report/full.json"))).report(out="infra")
    names = result.report.names
    assert names is not None and [c.cloud for c in names.clouds] == ["aws"]
    assert [n.type for n in names.invalid] == ["aws_s3_bucket"] and len(names.off_convention) == 1
