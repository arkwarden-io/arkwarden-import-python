# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


@pytest.fixture(scope="session")
def release(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A test release: 18 archives whose binary is a stand-in script."""
    out = tmp_path_factory.mktemp("release")
    subprocess.run(
        [sys.executable, str(SCRIPTS / "make_test_release.py"), "--version", "v0.1.0", "--out", str(out)],
        check=True,
        capture_output=True,
    )
    return out


posix = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in binary is a shell script")
