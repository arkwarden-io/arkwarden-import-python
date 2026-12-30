#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Install the built packages in a clean environment on this machine and run them.

    smoke.py --wheels dist/python --cloud aws

Checks that `arkwarden-import version --format json` runs through the launcher
the wheels install, that it speaks contract 1 and the cloud asked for, and that
the typed client in the same environment finds the binary and reads the same
version.

Used by the release workflow on every platform it publishes for, and by CI on
a test release (a stand-in binary) on Linux, macOS and Windows.
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

from pkgcommon import PLATFORMS, Platform

REQUIREMENTS = Path(__file__).resolve().parent.parent / "requirements-smoke.txt"


def host() -> Platform:
    machine = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[platform.machine().lower()]
    goos = {"linux": "linux", "darwin": "darwin", "win32": "windows"}[sys.platform]
    return next(p for p in PLATFORMS if (p.goos, p.goarch) == (goos, machine))


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


def check_version(output: str, cloud: str) -> None:
    info = json.loads(output)
    assert info["contract"] == 1, info
    assert info["cloud"] == [cloud], info


def pick(wheels: Path, pattern: str) -> Path:
    found = sorted(wheels.glob(pattern))
    if len(found) != 1:
        raise SystemExit(f"want one file like {pattern} in {wheels}, found {[p.name for p in found]}")
    return found[0]


def local_packages(wheels: Path, cloud: str) -> list[Path]:
    """The three packages to install for a cloud, from the directory: the client, the types and
    the binary package of this machine."""
    tags = ".".join(host().wheel_tags)
    return [
        pick(wheels, "arkwarden_import-*-py3-none-any.whl"),
        pick(wheels, "arkwarden_import_types-*-py3-none-any.whl"),
        pick(wheels, f"arkwarden_import_{cloud}-*-py3-none-{tags}.whl"),
    ]


# Run in the environment: every package of ours was installed from a file of the directory.
CHECK_SOURCES = """
import importlib.metadata as m, json, sys
for name, wheel in zip(sys.argv[1::2], sys.argv[2::2]):
    direct = m.distribution(name).read_text("direct_url.json")
    assert direct and json.loads(direct)["url"].endswith("/" + wheel), (name, direct)
"""


def smoke_python(wheels: Path, cloud: str) -> None:
    with tempfile.TemporaryDirectory(prefix="ak-smoke-") as tmp:
        venv = Path(tmp) / "venv"
        run([sys.executable, "-m", "venv", str(venv)])
        bin_dir = venv / ("Scripts" if sys.platform == "win32" else "bin")
        python = bin_dir / ("python.exe" if sys.platform == "win32" else "python")
        # The dependencies come from PyPI, pinned with hashes; our packages are named by their files
        # and installed without dependencies, so nothing but the directory can supply them.
        packages = local_packages(wheels, cloud)
        pip = [str(python), "-m", "pip"]
        run([*pip, "install", "--quiet", "--require-hashes", "-r", str(REQUIREMENTS)])
        run([*pip, "install", "--quiet", "--no-deps", *map(str, packages)])
        run([*pip, "check"])  # what the packages declare is what was installed
        names = ["arkwarden-import", "arkwarden-import-types", f"arkwarden-import-{cloud}"]
        run([str(python), "-c", CHECK_SOURCES, *[a for n, p in zip(names, packages, strict=True) for a in (n, p.name)]])
        launcher = bin_dir / ("arkwarden-import.exe" if sys.platform == "win32" else "arkwarden-import")
        check_version(run([str(launcher), "version", "--format", "json"]).stdout, cloud)
        code = (
            "import json, sys\n"
            f"from arkwarden_import import Client\n"
            f"print(Client({cloud!r}).version().model_dump_json())\n"
        )
        check_version(run([str(python), "-c", code]).stdout, cloud)
        installed = run([str(python), "-m", "pip", "list", "--format", "json"]).stdout
        names = {p["name"] for p in json.loads(installed)}
        assert {"arkwarden-import", "arkwarden-import-types", f"arkwarden-import-{cloud}"} <= names, names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wheels", type=Path, required=True)
    parser.add_argument("--cloud", required=True)
    args = parser.parse_args()
    smoke_python(args.wheels.resolve(), args.cloud)
    print(f"python smoke test passed on {host().goos}/{host().goarch}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
