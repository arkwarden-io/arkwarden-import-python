# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCUMENTS = ROOT / "conformance" / "documents"

posix = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in binary is a shell script")

VERSION_JSON = {
    "version": "v0.1.0",
    "cloud": ["aws"],
    "engine_support": {
        "terraform": {"minimum": "1.5.0", "tested": "1.17.0"},
        "opentofu": {"minimum": "1.6.0", "tested": "1.13.0"},
    },
    "contract": 1,
    "commit": "unknown",
}

# A stand-in for the binary. `version` prints $STUB_VERSION; any other command logs its arguments to
# $STUB_LOG, writes $STUB_WRITE to $STUB_WRITE_TO as the binary does (a temporary file, renamed), prints $STUB_STDOUT (a file) to stdout and $STUB_STDERR (a file) to stderr, and exits $STUB_EXIT.
STUB = """#!/bin/sh
if [ "$1" = "version" ]; then
  [ -n "$STUB_LOG" ] && echo "version" >> "$STUB_LOG"
  cat "$STUB_VERSION"
  exit 0
fi
if [ -n "$STUB_LOG" ]; then
  { for a in "$@"; do printf '%s\\n' "$a"; done; echo "--"; } >> "$STUB_LOG"
fi
[ -n "$STUB_SLEEP" ] && { trap 'exit 143' TERM; trap 'exit 130' INT; }
[ -n "$STUB_PIDFILE" ] && { echo $$ > "$STUB_PIDFILE.tmp" && mv "$STUB_PIDFILE.tmp" "$STUB_PIDFILE"; }
[ -n "$STUB_SLEEP" ] && { i=0; while [ $i -lt $STUB_SLEEP ]; do sleep 0.05 & wait $!; i=$((i+1)); done; }
[ -n "$STUB_STDERR" ] && cat "$STUB_STDERR" >&2
[ -n "$STUB_WRITE" ] && cp "$STUB_WRITE" "$STUB_WRITE_TO.tmp" && mv "$STUB_WRITE_TO.tmp" "$STUB_WRITE_TO"
[ -n "$STUB_STDOUT" ] && cat "$STUB_STDOUT"
exit "${STUB_EXIT:-0}"
"""


@dataclass
class Stub:
    path: Path
    work: Path

    def env(
        self,
        *,
        stdout: str | Path | None = None,
        stderr: str = "",
        exit: int = 0,
        version: dict | None = None,
        **extra: str,
    ) -> dict[str, str]:
        version_file = self.work / "version.json"
        version_file.write_text(json.dumps(version if version is not None else VERSION_JSON))
        env = {"STUB_VERSION": str(version_file), "STUB_EXIT": str(exit), "STUB_LOG": str(self.log)}
        if stdout is not None:
            out = self.work / "stdout"
            out.write_text(stdout) if isinstance(stdout, str) else out.write_bytes(Path(stdout).read_bytes())
            env["STUB_STDOUT"] = str(out)
        if stderr:
            err = self.work / "stderr"
            err.write_text(stderr)
            env["STUB_STDERR"] = str(err)
        env.update(extra)
        return env

    @property
    def log(self) -> Path:
        return self.work / "log"

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        calls, current = [], []
        for line in self.log.read_text().splitlines():
            if line == "--":
                calls.append(current)
                current = []
            elif line == "version":
                calls.append(["version"])
            else:
                current.append(line)
        return calls


@pytest.fixture
def stub(tmp_path: Path) -> Stub:
    work = tmp_path / "stub"
    work.mkdir()
    path = work / "arkwarden-import"
    path.write_text(STUB)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return Stub(path, work)


@pytest.fixture
def document() -> Callable[[str], str]:
    return lambda name: (DOCUMENTS / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def short_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    """A command that is asked to stop gets a second, not ten, before it is ended."""
    from arkwarden_import import process

    monkeypatch.setattr(process, "GRACE", 1.0)
