# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Run the binary, sync and async, stream its stderr and wait for its exit."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import ntpath
import os
import signal
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .errors import BinaryNotFound

StderrCallback = Callable[[str], Any]
"""Called with each line of stderr (without the newline) as it arrives; may be async in the async client."""

GRACE = 10.0
"""Seconds a command gets to stop after it was asked to, before it is ended."""

STOP_ENV = "ARKWARDEN_IMPORT_STOP_ON_STDIN_CLOSE"
"""Set for the binary: it takes the end of its stdin as Ctrl-C, stops gracefully and writes its report.
A binary that predates it ignores the variable."""


@dataclass(frozen=True)
class Raw:
    exit_code: int
    stdout: str
    stderr: str


def _graceful(args: Sequence[str]) -> bool:
    """Whether the command is stopped by closing its stdin: not `mcp`, which reads its protocol there."""
    return not (args and args[0] == "mcp")


def _environment(env: Mapping[str, str] | None, graceful: bool) -> dict[str, str]:
    merged = {**os.environ, **(env or {})}
    if graceful:
        merged[STOP_ENV] = "true"
    return merged


def _close_stdin(proc: subprocess.Popen[bytes]) -> None:
    if proc.stdin is not None:
        with contextlib.suppress(OSError, ValueError):
            proc.stdin.close()


def _windows() -> bool:
    return sys.platform == "win32"


def _signal_group(pid: int, *, kill: bool = False) -> None:
    """POSIX: send SIGTERM, or SIGKILL, to the command and the processes it started.

    The command leads a session, and so a process group, of its own, whose id is its pid. A group
    that has ended already is no error, nor is one macOS refuses to signal because only its ended,
    unreaped command is left.
    """
    if sys.platform != "win32":
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL if kill else signal.SIGTERM)


def _taskkill(pid: int) -> bool:
    """End a process and the processes it started, at once; False if that did not work.

    Python's `kill` is TerminateProcess on Windows, which leaves Terraform, which the binary runs,
    orphaned. taskkill is run by its full path, from System32: Windows would otherwise look in the
    working directory, the repository being imported, first.
    """
    system32 = ntpath.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32")
    try:
        done = subprocess.run(
            [ntpath.join(system32, "taskkill.exe"), "/pid", str(pid), "/t", "/f"],
            cwd=system32,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=GRACE,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Windows: taskkill the command and its children, falling back to killing the command alone."""
    if not _taskkill(proc.pid) and proc.poll() is None:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def run_sync(
    binary: str,
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    on_stderr: StderrCallback | None = None,
    timeout: float | None = None,
) -> Raw:
    """Run the binary to its end.

    Its stdin is a pipe of its own, never the caller's, so nothing waits for a person. It stays open
    while the command runs, and closing it is how the command is asked to stop.
    """
    graceful = _graceful(args)
    try:
        proc = subprocess.Popen(
            [binary, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(env, graceful),
            cwd=cwd,
            start_new_session=not _windows(),
        )
    except FileNotFoundError as err:
        raise BinaryNotFound(f"cannot run {binary}: {err}") from err
    assert proc.stdout is not None and proc.stderr is not None
    out_chunks: list[bytes] = []
    err_lines: list[bytes] = []
    callback_errors: list[Exception] = []

    def read_stdout() -> None:
        assert proc.stdout is not None
        out_chunks.append(proc.stdout.read())

    def pump() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            err_lines.append(line)
            if on_stderr is not None and not callback_errors:
                try:
                    on_stderr(_decode(line).rstrip("\r\n"))
                except Exception as err:
                    # Keep reading, so the command never blocks on a full pipe while it stops,
                    # and stop it: the error is raised below, as the async client does.
                    callback_errors.append(err)
                    _stop_soon(proc, graceful)

    readers = [threading.Thread(target=read_stdout, daemon=True), threading.Thread(target=pump, daemon=True)]
    for reader in readers:
        reader.start()
    try:
        proc.wait(timeout=timeout)
    except BaseException:
        _stop_sync(proc, graceful)
        raise
    finally:
        _close_stdin(proc)
        for reader in readers:
            reader.join(timeout=GRACE)
    if callback_errors:
        raise callback_errors[0]
    return Raw(proc.returncode, _decode(b"".join(out_chunks)), _decode(b"".join(err_lines)))


def _stop_sync(proc: subprocess.Popen[bytes], graceful: bool) -> None:
    """Stop the command: close its stdin and give it the grace period, then end it.

    The binary takes the end of its stdin as Ctrl-C and writes its report. If it does not stop, or is
    an older one that ignores that, its process group is sent SIGTERM, and SIGKILL after another
    grace period, which ends the processes it started too. What is left of the group once the command
    has stopped is killed. On Windows, where nothing can send it Ctrl-C, it is ended then with the
    processes it started.
    """
    if proc.poll() is not None:
        return
    if graceful:
        _close_stdin(proc)
        try:
            proc.wait(timeout=GRACE)
            if not _windows():
                _signal_group(proc.pid, kill=True)
            return
        except subprocess.TimeoutExpired:
            pass
    if _windows():
        _kill_tree(proc)
        proc.wait()
        return
    _signal_group(proc.pid)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=GRACE)
    _signal_group(proc.pid, kill=True)
    proc.wait()


def _stop_soon(proc: subprocess.Popen[bytes], graceful: bool) -> None:
    """Like _stop_sync, but without waiting: for the thread that must go on reading the command's output."""
    if graceful:
        _close_stdin(proc)
    threading.Thread(target=_stop_sync, args=(proc, graceful), daemon=True).start()


async def _stop_async(proc: asyncio.subprocess.Process, graceful: bool) -> None:
    """The same, for asyncio."""
    if proc.returncode is not None:
        return
    if graceful:
        _close_async_stdin(proc)
        try:
            await asyncio.wait_for(proc.wait(), GRACE)
            if not _windows():
                _signal_group(proc.pid, kill=True)
            return
        except TimeoutError:
            pass
    if _windows():
        if not await asyncio.to_thread(_taskkill, proc.pid) and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        await proc.wait()
        return
    _signal_group(proc.pid)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), GRACE)
    _signal_group(proc.pid, kill=True)
    await proc.wait()


def _close_async_stdin(proc: asyncio.subprocess.Process) -> None:
    if proc.stdin is not None:
        with contextlib.suppress(OSError, RuntimeError):
            proc.stdin.close()


async def run_async(
    binary: str,
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    on_stderr: StderrCallback | None = None,
    timeout: float | None = None,  # noqa: ASYNC109 (a plain number of seconds, as in the sync client)
) -> Raw:
    """The same, for asyncio. Cancelling the task stops the command."""
    graceful = _graceful(args)
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_environment(env, graceful),
            cwd=cwd,
            start_new_session=not _windows(),
        )
    except FileNotFoundError as err:
        raise BinaryNotFound(f"cannot run {binary}: {err}") from err
    assert proc.stdout is not None and proc.stderr is not None
    err_lines: list[bytes] = []

    async def lines() -> AsyncIterator[bytes]:
        # Not `async for line in proc.stderr`: that refuses a line over the stream's limit (64 KiB),
        # and a long diagnostic must not end the run. The sync client has no such limit either.
        assert proc.stderr is not None
        pending = b""
        while chunk := await proc.stderr.read(1 << 16):
            pending += chunk
            *complete, pending = pending.split(b"\n")
            for line in complete:
                yield line + b"\n"
        if pending:
            yield pending

    async def pump() -> None:
        async for line in lines():
            err_lines.append(line)
            if on_stderr is not None:
                result = on_stderr(_decode(line).rstrip("\r\n"))
                if inspect.isawaitable(result):
                    await result

    async def everything() -> bytes:
        assert proc.stdout is not None
        out, _ = await asyncio.gather(proc.stdout.read(), pump())
        await proc.wait()
        return out

    try:
        out = await asyncio.wait_for(everything(), timeout)
    except BaseException:
        await _stop_async(proc, graceful)
        raise
    finally:
        _close_async_stdin(proc)
    assert proc.returncode is not None
    return Raw(proc.returncode, _decode(out), _decode(b"".join(err_lines)))
