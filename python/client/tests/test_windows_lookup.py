# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Windows: a bare program name never starts a program planted in the current directory."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from arkwarden_import import Client

from .conftest import VERSION_JSON

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows searches the current directory before PATH")


def _fake_exe(directory: Path, ran: Path) -> None:
    """A real `arkwarden-import.exe` that leaves `ran` behind and prints a version document: the
    launcher pip uses for console scripts, then a `#!` line, then the script in a zip."""
    import pip._vendor.distlib

    script = f"import pathlib\npathlib.Path({str(ran)!r}).touch()\nprint({json.dumps(VERSION_JSON)!r})\n"
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("__main__.py", script)
    launcher = Path(pip._vendor.distlib.__file__).with_name("t64.exe").read_bytes()
    directory.mkdir()
    shebang = f'#!"{sys.executable}"\r\n'.encode()
    (directory / "arkwarden-import.exe").write_bytes(launcher + shebang + archive.getvalue())


@pytest.fixture
def ran(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """One binary on PATH and one planted in the current directory; returns what each leaves when run."""
    installed, planted = tmp_path / "installed-ran", tmp_path / "planted-ran"
    _fake_exe(tmp_path / "bin", installed)
    _fake_exe(tmp_path / "repo", planted)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path / "repo")
    # The plant works: left to Windows, the bare name starts the file in the current directory.
    subprocess.run(["arkwarden-import"], check=True, capture_output=True)
    assert planted.exists() and not installed.exists()
    planted.unlink()
    return installed, planted


def test_the_command_runs_the_installed_binary_for_a_bare_name(ran):
    installed, planted = ran
    env = {**os.environ, "ARKWARDEN_IMPORT_BINARY": "arkwarden-import"}
    done = subprocess.run([sys.executable, "-m", "arkwarden_import", "version"], env=env, capture_output=True)
    assert done.returncode == 0, done.stderr
    assert installed.exists() and not planted.exists()


def test_the_client_runs_the_installed_binary_for_a_bare_name(ran):
    installed, planted = ran
    Client("aws", binary="arkwarden-import").version()
    assert installed.exists() and not planted.exists()
