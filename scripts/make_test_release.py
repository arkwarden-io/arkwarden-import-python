#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Make the archives of a release the way GoReleaser lays them out, for the
tests of the packaging scripts: 3 clouds x 6 platforms.

    make_test_release.py --version v0.1.0 --out work/test-release [--binary PATH]

--binary is a real binary, used for the platform of this machine; every other
archive gets a small stand-in that prints a version document.
"""

from __future__ import annotations

import argparse
import io
import platform as host
import sys
import tarfile
import zipfile
from pathlib import Path

from pkgcommon import BINARY, CLOUDS, LICENSE_FILES, PLATFORMS, Platform, archive_name, parse_version

HOST_OS = {"linux": "linux", "darwin": "darwin", "windows": "windows"}.get(sys.platform.replace("win32", "windows"), "")
HOST_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(host.machine().lower(), "")

STANDIN = """#!/bin/sh
# a stand-in for the arkwarden-import binary of a test release
case "$1" in
  version) echo '{"version": "STANDIN", "cloud": ["CLOUD"], "engine_support": {"terraform": {"minimum": "1.5.0", "tested": "1.17.0"}, "opentofu": {"minimum": "1.6.0", "tested": "1.13.0"}}, "contract": 1, "commit": "unknown"}' ;;
  exit) exit "$2" ;;
  args) shift; for a in "$@"; do echo "$a"; done ;;
  wait) trap 'exit 143' TERM; trap 'exit 130' INT; echo ready; while true; do sleep 0.05; done ;;
  *) echo "stand-in: $*" >&2; exit 2 ;;
esac
"""


def add(archive: Path, platform: Platform, files: dict[str, tuple[bytes, int]]) -> None:
    if platform.goos == "windows":
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, (data, _mode) in files.items():
                zf.writestr(name, data)
        return
    with tarfile.open(archive, "w:gz") as tf:
        for name, (data, mode) in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--binary", type=Path)
    args = parser.parse_args()
    version = parse_version(args.version)
    args.out.mkdir(parents=True, exist_ok=True)
    for cloud in CLOUDS:
        for platform in PLATFORMS:
            real = args.binary is not None and (platform.goos, platform.goarch) == (HOST_OS, HOST_ARCH)
            body = (
                args.binary.read_bytes()
                if real and args.binary
                else STANDIN.replace("CLOUD", cloud).replace("STANDIN", f"v{version.go}").encode()
            )
            files: dict[str, tuple[bytes, int]] = {f"{BINARY}{platform.exe}": (body, 0o755)}
            for name in LICENSE_FILES:
                files[name] = (f"TEST COPY OF {name}\n".encode(), 0o644)
            files["README.md"] = (b"test release\n", 0o644)
            add(args.out / archive_name(version, cloud, platform), platform, files)
    print(f"wrote {len(CLOUDS) * len(PLATFORMS)} archives to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
