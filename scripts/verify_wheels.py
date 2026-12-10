#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Check the built packages against what they must be, rebuilt from the sources and the verified archives.

    verify_wheels.py --version v0.1.0 --archives work/archives --wheels dist/python

The archives are the ones scripts/fetch_release.py downloaded and checked (the cosign signature
of the checksums, each archive against them, each archive's provenance), and the checkout is the
commit being released, with the version stamped in (scripts/set_version.py). This rebuilds every
package from them: the binary wheels with scripts/build_wheels.py, the types and the client (wheel
and sdist) with the build backend the repository names. Then it compares, for every package, the
files in it, name by name and byte by byte (not the timestamps), with the ones that were built, and
fails on a file that is extra, missing or different. It also checks that RECORD lists each file of
a wheel with its hash, and that nothing in any package is a `.pth` file (Python runs it at startup),
a `.data/` entry (it installs files outside the package), a path that leaves the package, or, in an
sdist, a setup.py or anything but a regular file.

The rebuilding needs the packages of requirements-verify.txt (hatchling and build), installed with
their hashes; the rest is the standard library.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import build_wheels
from pkgcommon import CLOUDS, PLATFORMS, ROOT, Version, archive_name, parse_version

Files = dict[str, tuple[bytes, int]]
"""The files of a package: the name, the bytes and the permission bits."""

PURE = ("types", "client")


def read_wheel(path: Path) -> Files:
    """Read a wheel. A name the archive holds twice is refused, since installers and this check
    could each take a different one of the two."""
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            twice = sorted({n for n in names if names.count(n) > 1})
            raise ValueError(f"{path.name}: holds {', '.join(twice)} more than once")
        return {i.filename: (zf.read(i), (i.external_attr >> 16) & 0o777) for i in infos}


def read_sdist(path: Path) -> tuple[Files, list[str]]:
    files: Files = {}
    problems = []
    with tarfile.open(path, "r:gz") as tf:
        for member in tf.getmembers():
            if member.isdir():
                continue
            if not member.isfile():
                problems.append(f"{path.name}: {member.name} is not a regular file")
                continue
            if member.name in files:
                problems.append(f"{path.name}: holds {member.name} more than once")
                continue
            handle = tf.extractfile(member)
            assert handle is not None
            files[member.name] = (handle.read(), member.mode & 0o777)
    return files, problems


def forbidden(package: str, names: list[str]) -> list[str]:
    """The files no package of ours may hold."""
    problems = []
    for name in names:
        parts = PurePosixPath(name).parts
        if name.endswith(".pth"):
            problems.append(f"{package}: {name} runs when Python starts")
        if any(part.endswith(".data") for part in parts[:-1]):
            problems.append(f"{package}: {name} is installed outside the package")
        if name.startswith("/") or ".." in parts:
            problems.append(f"{package}: {name} is outside the package")
        if parts and parts[-1] == "setup.py" and len(parts) <= 2:
            problems.append(f"{package}: {name} runs when the package is built")
    return problems


def check_record(package: str, files: Files) -> list[str]:
    """RECORD lists every file of the wheel but itself, with the hash and the size of what is in it."""
    records = [n for n in files if n.count("/") == 1 and n.endswith(".dist-info/RECORD")]
    if len(records) != 1:
        return [f"{package}: it has {len(records)} RECORD files, not one"]
    listed = {}
    for row in csv.reader(io.StringIO(files[records[0]][0].decode("utf-8"))):
        if row:
            listed[row[0]] = row[1:]
    problems = [f"{package}: {n} is not in RECORD" for n in sorted(set(files) - set(listed))]
    for name, row in sorted(listed.items()):
        if name not in files:
            problems.append(f"{package}: RECORD lists {name}, which is not in it")
        elif name != records[0]:
            digest = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(files[name][0]).digest()).rstrip(b"=").decode()
            if row != [digest, str(len(files[name][0]))]:
                problems.append(f"{package}: RECORD has not the hash of {name}")
    return problems


def compare(package: str, built: Files, rebuilt: Files) -> list[str]:
    problems = [f"{package}: {n} is not in the rebuilt package" for n in sorted(set(built) - set(rebuilt))]
    problems += [f"{package}: {n} is missing, the rebuilt package has it" for n in sorted(set(rebuilt) - set(built))]
    for name in sorted(set(built) & set(rebuilt)):
        if built[name] != rebuilt[name]:
            problems.append(f"{package}: {name} is not the one of the rebuilt package")
    return problems


def rebuild(version: Version, archives: Path, root: Path, out: Path) -> None:
    """Every package of the release, from the archives and the checkout in `root`."""
    for cloud in CLOUDS:
        for platform in PLATFORMS:
            build_wheels.build_wheel(cloud, platform, version, archives / archive_name(version, cloud, platform), out)
    for package in PURE:
        subprocess.run(
            [sys.executable, "-m", "build", "--no-isolation", str(root / "python" / package), "--outdir", str(out)],
            check=True,
            capture_output=True,
        )


def verify(wheels: Path, rebuilt: Path) -> list[str]:
    """What is wrong with the packages in `wheels`, given the same packages rebuilt in `rebuilt`."""
    problems = []
    expected = {p.name for p in rebuilt.iterdir()}
    problems += [f"{n} is missing" for n in sorted(expected - {p.name for p in wheels.iterdir()})]
    problems += [f"{n}: not a package of this release" for n in sorted({p.name for p in wheels.iterdir()} - expected)]
    for name in sorted(expected & {p.name for p in wheels.iterdir()}):
        if name.endswith(".whl"):
            try:
                built = read_wheel(wheels / name)
            except ValueError as err:
                problems.append(str(err))
                continue
            other = read_wheel(rebuilt / name)
            problems += check_record(name, built)
        else:
            built, sdist_problems = read_sdist(wheels / name)
            other, _ = read_sdist(rebuilt / name)
            problems += sdist_problems
        problems += forbidden(name, list(built))
        problems += compare(name, built, other)
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--archives", type=Path, required=True, help="the verified archives of the release")
    parser.add_argument("--wheels", type=Path, required=True, help="the directory with the built packages")
    args = parser.parse_args()
    version = parse_version(args.version)
    with tempfile.TemporaryDirectory(prefix="ak-rebuilt-") as tmp:
        rebuilt = Path(tmp)
        rebuild(version, args.archives, ROOT, rebuilt)
        problems = verify(args.wheels, rebuilt)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(f"the packages in {args.wheels} are the ones rebuilt from the verified archives and this commit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
