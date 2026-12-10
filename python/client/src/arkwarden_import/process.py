# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Run the binary, sync and async, stream its stderr and wait for its exit."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import ntpath
import os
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
"""Seconds a command gets to stop after it was asked to, before it is killed."""


@dataclass(frozen=True)
class Raw:
    exit_code: int
    stdout: str
    stderr: str


def _environment(env: Mapping[str, str] | None) -> dict[str, str]:
    return {**os.environ, **(env or {})}


def _windows() -> bool:
    return sys.platform == "win32"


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
    """Run the binary to its end. stdin is closed, so nothing waits for a person."""
    try:
        proc = subprocess.Popen(
            [binary, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_environment(env),
            cwd=cwd,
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
                    _stop_soon(proc)

    readers = [threading.Thread(target=read_stdout, daemon=True), threading.Thread(target=pump, daemon=True)]
    for reader in readers:
        reader.start()
    try:
        proc.wait(timeout=timeout)
    except BaseException:
        _stop_sync(proc)
        raise
    finally:
        for reader in readers:
            reader.join(timeout=GRACE)
    if callback_errors:
        raise callback_errors[0]
    return Raw(proc.returncode, _decode(b"".join(out_chunks)), _decode(b"".join(err_lines)))


def _stop_sync(proc: subprocess.Popen[bytes]) -> None:
    """Ask the command to stop as it would on Ctrl-C, and kill it if it doesn't.

    On Windows nothing can send it Ctrl-C, and the binary writes its report only when it gets one, so it
    is ended at once with the processes it started.
    """
    if proc.poll() is not None:
        return
    if _windows():
        _kill_tree(proc)
        proc.wait()
        return
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.terminate()
    try:
        proc.wait(timeout=GRACE)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _stop_soon(proc: subprocess.Popen[bytes]) -> None:
    """Like _stop_sync, but without waiting: for the thread that must go on reading the command's output."""
    if _windows():
        _kill_tree(proc)
        return
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.terminate()

    def kill() -> None:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()  # does nothing if the command has ended by now

    killer = threading.Timer(GRACE, kill)
    killer.daemon = True
    killer.start()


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
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_environment(env),
            cwd=cwd,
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
        if proc.returncode is None:
            if _windows():
                if not await asyncio.to_thread(_taskkill, proc.pid) and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                await proc.wait()
            else:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), GRACE)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
        raise
    assert proc.returncode is not None
    return Raw(proc.returncode, _decode(out), _decode(b"".join(err_lines)))
