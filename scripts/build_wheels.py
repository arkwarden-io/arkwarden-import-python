#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Build the binary wheels, one for each cloud and platform, from the archives
of a verified ArkWarden Import release.

    build_wheels.py --version v0.1.0 --archives work/v0.1.0/archives --out dist/wheels

Nothing is compiled: the binary in each wheel is the one in the release archive,
byte for byte. The wheel is written by hand (zipfile) so that the tags, the
executable bit and the timestamps are exactly what is wanted: a Linux wheel
carries the tags of glibc and musl, because the binary is static.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import sys
import tempfile
import zipfile
from pathlib import Path

from pkgcommon import (
    BINARY,
    CLOUDS,
    DOCS_URL,
    ISSUES_URL,
    LICENSE_EXPRESSION,
    LICENSE_FILES,
    PACKAGES_URL,
    PLATFORMS,
    ROOT,
    SOURCE_URL,
    Platform,
    Version,
    archive_name,
    parse_version,
    sha256_file,
    source_note,
    unpack,
)

TEMPLATE = ROOT / "python" / "binary" / "template"
EPOCH = 315532800  # 1980-01-01, the earliest time a zip can hold; wheels are reproducible


def dist_name(cloud: str) -> str:
    return f"arkwarden-import-{cloud}"


def module_name(cloud: str) -> str:
    return f"arkwarden_import_{cloud}"


def b64(digest: bytes) -> str:
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def render(template: str, cloud: str, version: Version, platform: Platform) -> str:
    text = (TEMPLATE / template).read_text(encoding="utf-8")
    for key, value in {
        "@CLOUD@": cloud,
        "@VERSION@": version.pypi,
        "@TAG@": version.tag,
        "@PLATFORM@": f"{platform.goos}/{platform.goarch}",
    }.items():
        text = text.replace(key, value)
    return text


def metadata(cloud: str, version: Version, readme: str) -> str:
    lines = [
        "Metadata-Version: 2.4",
        f"Name: {dist_name(cloud)}",
        f"Version: {version.pypi}",
        f"Summary: The ArkWarden Import {cloud} binary, unchanged from the release, for pip",
        f"Project-URL: Homepage, {PACKAGES_URL}",
        f"Project-URL: Documentation, {DOCS_URL}",
        f"Project-URL: Issues, {ISSUES_URL}",
        f"Project-URL: Source, {SOURCE_URL}/tree/{version.tag}",
        f"License-Expression: {LICENSE_EXPRESSION}",
        *(f"License-File: {name}" for name in LICENSE_FILES),
        "License-File: SOURCE.txt",
        "Classifier: Development Status :: 4 - Beta",
        "Classifier: Environment :: Console",
        "Classifier: Programming Language :: Other",
        "Requires-Python: >=3.9",
        "Description-Content-Type: text/markdown",
        "",
        readme,
    ]
    return "\n".join(lines)


class WheelWriter:
    """Writes a wheel and its RECORD."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.zip = zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9)
        self.record: list[tuple[str, str, int]] = []

    def _info(self, name: str, mode: int) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = (0o100000 | mode) << 16
        info.create_system = 3  # Unix: the mode is kept
        return info

    def add_bytes(self, name: str, data: bytes, mode: int = 0o644) -> None:
        self.zip.writestr(self._info(name, mode), data, compresslevel=9)
        self.record.append((name, "sha256=" + b64(hashlib.sha256(data).digest()), len(data)))

    def add_file(self, name: str, path: Path, mode: int = 0o644) -> None:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as src, self.zip.open(self._info(name, mode), "w", force_zip64=True) as out:
            while chunk := src.read(1 << 20):
                digest.update(chunk)
                size += len(chunk)
                out.write(chunk)
        self.record.append((name, "sha256=" + b64(digest.digest()), size))

    def close(self, dist_info: str) -> None:
        name = f"{dist_info}/RECORD"
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerows(self.record)
        writer.writerow([name, "", ""])
        self.zip.writestr(self._info(name, 0o644), out.getvalue().encode())
        self.zip.close()


def build_wheel(cloud: str, platform: Platform, version: Version, archive: Path, out_dir: Path) -> Path:
    module = module_name(cloud)
    dist_info = f"{module}-{version.pypi}.dist-info"
    tag = ".".join(platform.wheel_tags)
    wheel = out_dir / f"{module}-{version.pypi}-py3-none-{tag}.whl"
    with tempfile.TemporaryDirectory(prefix="ak-unpack-") as tmp:
        unpacked = unpack(archive, Path(tmp), platform)
        binary_sha = sha256_file(unpacked.binary)
        note = source_note(version, cloud, platform, sha256_file(archive), binary_sha)
        readme = render("README.md.tmpl", cloud, version, platform)
        w = WheelWriter(wheel)
        w.add_bytes(f"{module}/__init__.py", render("__init__.py.tmpl", cloud, version, platform).encode())
        w.add_bytes(f"{module}/py.typed", b"")
        w.add_bytes(f"{module}/SOURCE.txt", note.encode())
        w.add_file(f"{module}/bin/{BINARY}{platform.exe}", unpacked.binary, mode=0o755)
        w.add_bytes(f"{dist_info}/METADATA", metadata(cloud, version, readme).encode())
        w.add_bytes(
            f"{dist_info}/WHEEL",
            (
                "Wheel-Version: 1.0\nGenerator: arkwarden-import-python (scripts/build_wheels.py)\n"
                "Root-Is-Purelib: false\n" + "".join(f"Tag: py3-none-{t}\n" for t in platform.wheel_tags)
            ).encode(),
        )
        for name, path in unpacked.licenses.items():
            w.add_bytes(f"{dist_info}/licenses/{name}", path.read_bytes())
        w.add_bytes(f"{dist_info}/licenses/SOURCE.txt", note.encode())
        w.close(dist_info)
    return wheel


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True, help="the release, such as v0.1.0 or v0.1.0-rc.1")
    parser.add_argument("--archives", type=Path, required=True, help="the directory with the release archives")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "wheels")
    parser.add_argument("--clouds", default=",".join(CLOUDS))
    parser.add_argument("--platforms", help="only these, as goos/goarch (default: all six)")
    args = parser.parse_args()

    version = parse_version(args.version)
    clouds = args.clouds.split(",")
    unknown = set(clouds) - set(CLOUDS)
    if unknown:
        parser.error(f"unknown clouds: {sorted(unknown)}")
    platforms = [p for p in PLATFORMS if not args.platforms or f"{p.goos}/{p.goarch}" in args.platforms.split(",")]
    args.out.mkdir(parents=True, exist_ok=True)
    for cloud in clouds:
        for platform in platforms:
            archive = args.archives / archive_name(version, cloud, platform)
            if not archive.is_file():
                print(f"missing {archive}", file=sys.stderr)
                return 1
            wheel = build_wheel(cloud, platform, version, archive, args.out)
            print(f"{wheel.name}  {wheel.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
