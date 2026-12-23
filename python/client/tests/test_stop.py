# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""How a command that is over its time, or cancelled, is stopped."""

from __future__ import annotations

import asyncio
import ntpath
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from arkwarden_import import AsyncClient, Client
from arkwarden_import import process as proc_module

from .conftest import posix

SYSTEM_ROOT = "C:\\Windows"
SYSTEM32 = ntpath.join(SYSTEM_ROOT, "System32")


class FakeTaskkill:
    """Stands for subprocess.run, which only taskkill is run with: records it, and ends the process it is given if it works."""

    def __init__(self, *, works: bool = True, raises: Exception | None = None) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.works = works
        self.raises = raises

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append((argv, kwargs))
        if self.raises is not None:
            raise self.raises
        if self.works:
            os.kill(int(argv[2]), signal.SIGKILL)
        return subprocess.CompletedProcess(argv, 0 if self.works else 1)


@pytest.fixture
def windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proc_module, "_windows", lambda: True)
    monkeypatch.setenv("SystemRoot", SYSTEM_ROOT)


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _sleeping(stub, document) -> dict[str, str]:
    return stub.env(stdout=document("report/sample.json"), STUB_SLEEP="600", STUB_PIDFILE=str(stub.work / "pid"))


def _assert_taskkill(taskkill: FakeTaskkill, pid: int) -> None:
    assert len(taskkill.calls) == 1
    argv, kwargs = taskkill.calls[0]
    assert argv == [ntpath.join(SYSTEM32, "taskkill.exe"), "/pid", str(pid), "/t", "/f"]
    assert kwargs["cwd"] == SYSTEM32  # never the imported repository, which Windows would search first


def test_taskkill_is_run_by_its_full_path_from_system32(monkeypatch, windows):
    taskkill = FakeTaskkill(works=False)
    monkeypatch.setattr(subprocess, "run", taskkill)
    assert proc_module._taskkill(1234) is False
    argv, kwargs = taskkill.calls[0]
    assert argv == ["C:\\Windows\\System32\\taskkill.exe", "/pid", "1234", "/t", "/f"]
    assert kwargs["cwd"] == "C:\\Windows\\System32" and kwargs["stdin"] is subprocess.DEVNULL


def test_taskkill_without_a_system_root_uses_the_default(monkeypatch):
    monkeypatch.delenv("SystemRoot", raising=False)
    taskkill = FakeTaskkill()
    monkeypatch.setattr(
        subprocess, "run", lambda argv, **kw: taskkill.calls.append((argv, kw)) or subprocess.CompletedProcess(argv, 0)
    )
    assert proc_module._taskkill(7) is True
    assert taskkill.calls[0][0][0] == "C:\\Windows\\System32\\taskkill.exe"


@posix
def test_on_windows_a_command_over_its_time_is_ended_with_its_children(stub, document, monkeypatch, windows):
    env = _sleeping(stub, document)
    taskkill = FakeTaskkill()
    monkeypatch.setattr(subprocess, "run", taskkill)
    with pytest.raises(subprocess.TimeoutExpired):
        Client("aws", binary=stub.path, env=env, timeout=0.5).import_()
    pid = int((stub.work / "pid").read_text())
    _assert_taskkill(taskkill, pid)
    assert _gone(pid)


@posix
@pytest.mark.parametrize("failure", [{"works": False}, {"raises": FileNotFoundError("taskkill.exe")}])
def test_on_windows_a_command_is_killed_if_taskkill_does_not_work(stub, document, monkeypatch, windows, failure):
    env = _sleeping(stub, document)
    monkeypatch.setattr(subprocess, "run", FakeTaskkill(**failure))
    with pytest.raises(subprocess.TimeoutExpired):
        Client("aws", binary=stub.path, env=env, timeout=0.5).import_()
    assert _gone(int((stub.work / "pid").read_text()))


@posix
async def test_on_windows_cancelling_a_command_ends_it_with_its_children(stub, document, monkeypatch, windows):
    env = _sleeping(stub, document)
    pidfile = stub.work / "pid"
    taskkill = FakeTaskkill()
    monkeypatch.setattr(subprocess, "run", taskkill)
    task = asyncio.create_task(AsyncClient("aws", binary=stub.path, env=env).import_())
    for _ in range(100):
        if pidfile.exists():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    pid = int(pidfile.read_text())
    _assert_taskkill(taskkill, pid)
    assert _gone(pid)


@posix
async def test_on_windows_an_async_command_is_killed_if_taskkill_does_not_work(stub, document, monkeypatch, windows):
    env = _sleeping(stub, document)
    pidfile = stub.work / "pid"
    monkeypatch.setattr(subprocess, "run", FakeTaskkill(works=False))
    with pytest.raises(TimeoutError):
        await AsyncClient("aws", binary=stub.path, env=env, timeout=0.5).import_()
    assert _gone(int(pidfile.read_text()))


# A command that starts a child of its own, as the binary starts Terraform. The child writes to a
# file as long as it lives.
PARENT = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", {child!r}, sys.argv[1]])
time.sleep(600)
"""
CHILD = """
import sys, time
while True:
    with open(sys.argv[1], "a") as f:
        f.write("x")
    time.sleep(0.1)
"""


def _alive_for(beat: Path) -> bool:
    before = beat.stat().st_size
    time.sleep(0.6)
    return beat.stat().st_size != before


def test_the_children_of_a_command_do_not_outlive_it(tmp_path):
    beat = tmp_path / "beat"
    script = tmp_path / "parent.py"
    script.write_text(PARENT.format(child=CHILD))
    with pytest.raises(subprocess.TimeoutExpired):
        proc_module.run_sync(sys.executable, [str(script), str(beat)], timeout=2)
    assert beat.exists() and not _alive_for(beat)


async def test_the_children_of_a_cancelled_command_do_not_outlive_it(tmp_path):
    beat = tmp_path / "beat"
    script = tmp_path / "parent.py"
    script.write_text(PARENT.format(child=CHILD))
    task = asyncio.create_task(proc_module.run_async(sys.executable, [str(script), str(beat)]))
    for _ in range(100):
        if beat.exists():
            break
        await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not _alive_for(beat)


# A command that stops when its stdin ends, as the binary does, but leaves the process it started.
LEAVES_ITS_CHILD = """
import subprocess, sys
subprocess.Popen([sys.executable, "-c", {child!r}, sys.argv[1]], stdin=subprocess.DEVNULL)
sys.stdin.read()
"""


@posix
def test_what_a_stopped_command_leaves_behind_is_ended(tmp_path):
    beat = tmp_path / "beat"
    script = tmp_path / "parent.py"
    script.write_text(LEAVES_ITS_CHILD.format(child=CHILD))
    with pytest.raises(subprocess.TimeoutExpired):
        proc_module.run_sync(sys.executable, [str(script), str(beat)], timeout=2)
    assert beat.exists() and not _alive_for(beat)


@posix
async def test_what_a_cancelled_command_leaves_behind_is_ended(tmp_path):
    beat = tmp_path / "beat"
    script = tmp_path / "parent.py"
    script.write_text(LEAVES_ITS_CHILD.format(child=CHILD))
    with pytest.raises(TimeoutError):
        await proc_module.run_async(sys.executable, [str(script), str(beat)], timeout=2)
    assert beat.exists() and not _alive_for(beat)


# ------------------------------------------------------------------ closing stdin first

# A stand-in that stops, as the binary does, when its stdin ends: it notes the variable it was given,
# waits for the end of stdin, notes that it came and exits as it would on Ctrl-C.
GRACEFUL = """#!/bin/sh
if [ "$1" = version ]; then cat "$STUB_VERSION"; exit 0; fi
echo "$ARKWARDEN_IMPORT_STOP_ON_STDIN_CLOSE" > "$STUB_ENVFILE"
echo $$ > "$STUB_PIDFILE"
cat > /dev/null
echo closed > "$STUB_CLOSED"
cat "$STUB_STDOUT"
exit 130
"""


@pytest.fixture
def graceful(stub, document):
    """The stand-in that stops when its stdin ends, and the environment to run it with."""
    stub.path.write_text(GRACEFUL)
    env = stub.env(
        stdout=document("report/interrupted.json"),
        STUB_ENVFILE=str(stub.work / "env"),
        STUB_PIDFILE=str(stub.work / "pid"),
        STUB_CLOSED=str(stub.work / "closed"),
    )
    return stub, env


@posix
def test_a_command_over_its_time_gets_its_stdin_closed_before_it_is_signalled(graceful, monkeypatch):
    stub, env = graceful
    monkeypatch.setattr(proc_module, "GRACE", 5.0)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):  # its stdin is a pipe that stays open: it would run on
        Client("aws", binary=stub.path, env=env, timeout=0.5).import_()
    assert (stub.work / "closed").read_text() == "closed\n"  # it saw the end of stdin, and was not signalled
    assert time.monotonic() - started < 4  # and nothing waited for the grace period
    assert (stub.work / "env").read_text() == "true\n"


@posix
async def test_an_async_command_over_its_time_gets_its_stdin_closed_first(graceful, monkeypatch):
    stub, env = graceful
    monkeypatch.setattr(proc_module, "GRACE", 5.0)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        await AsyncClient("aws", binary=stub.path, env=env, timeout=0.5).import_()
    assert (stub.work / "closed").read_text() == "closed\n"
    assert time.monotonic() - started < 4


@posix
async def test_cancelling_an_async_command_gets_its_stdin_closed_first(graceful, monkeypatch):
    stub, env = graceful
    monkeypatch.setattr(proc_module, "GRACE", 5.0)
    pidfile = stub.work / "pid"
    task = asyncio.create_task(AsyncClient("aws", binary=stub.path, env=env).import_())
    for _ in range(100):
        if pidfile.exists():
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (stub.work / "closed").read_text() == "closed\n"


@posix
def test_on_windows_a_command_that_stops_on_stdin_close_is_not_taskkilled(graceful, monkeypatch, windows):
    stub, env = graceful
    taskkill = FakeTaskkill()
    monkeypatch.setattr(subprocess, "run", taskkill)
    with pytest.raises(subprocess.TimeoutExpired):
        Client("aws", binary=stub.path, env=env, timeout=0.5).import_()
    assert (stub.work / "closed").exists() and taskkill.calls == []


@posix
def test_a_command_that_ignores_the_end_of_stdin_is_signalled_after_the_grace_period(stub, document):
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        Client("aws", binary=stub.path, env=_sleeping(stub, document), timeout=0.5).import_()
    assert time.monotonic() - started >= 1.5  # the timeout, then the grace period for stdin
    assert _gone(int((stub.work / "pid").read_text()))


ECHO_ENV = """#!/bin/sh
if [ "$1" = version ]; then cat "$STUB_VERSION"; exit 0; fi
echo "[$ARKWARDEN_IMPORT_STOP_ON_STDIN_CLOSE]"
"""


@posix
@pytest.mark.parametrize(("args", "expected"), [(["services"], "[true]"), (["mcp"], "[]")])
def test_the_binary_is_told_to_stop_on_stdin_close_except_for_mcp(stub, monkeypatch, args, expected):
    monkeypatch.delenv("ARKWARDEN_IMPORT_STOP_ON_STDIN_CLOSE", raising=False)
    stub.path.write_text(ECHO_ENV)
    client = Client("aws", binary=stub.path, env={"STUB_VERSION": stub.env()["STUB_VERSION"]})
    assert client.run(args).stdout.strip() == expected
    assert client.command(" ".join(args)).stdout.strip() == expected


@posix
def test_the_caller_s_environment_cannot_unset_the_variable(stub, monkeypatch):
    monkeypatch.setenv("ARKWARDEN_IMPORT_STOP_ON_STDIN_CLOSE", "false")
    stub.path.write_text(ECHO_ENV)
    client = Client("aws", binary=stub.path, env={"STUB_VERSION": stub.env()["STUB_VERSION"]})
    assert client.run(["services"]).stdout.strip() == "[true]"


@posix
async def test_the_async_client_sets_the_variable_too(stub):
    stub.path.write_text(ECHO_ENV)
    env = {"STUB_VERSION": stub.env()["STUB_VERSION"]}
    client = AsyncClient("aws", binary=stub.path, env=env)
    assert (await client.run(["services"])).stdout.strip() == "[true]"
    assert (await client.run(["mcp"])).stdout.strip() == "[]"


STDIN_KIND = """#!/bin/sh
if [ "$1" = version ]; then cat "$STUB_VERSION"; exit 0; fi
if [ -p /dev/stdin ]; then echo pipe; else echo other; fi
"""


@posix
def test_the_command_never_inherits_the_callers_stdin(stub):
    stub.path.write_text(STDIN_KIND)
    client = Client("aws", binary=stub.path, env={"STUB_VERSION": stub.env()["STUB_VERSION"]})
    assert client.run(["services"]).stdout.strip() == "pipe"
