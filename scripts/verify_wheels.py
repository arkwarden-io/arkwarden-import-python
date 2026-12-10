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
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import build_wheels
from pkgcommon import CLOUDS, PLATFORMS, ROOT, Version, archive_name, parse_version

Files = dict[str, tuple[bytes, int, int]]
"""The files of a package: the name, the bytes, the mode (the whole `external_attr` of a wheel's
entry, the permission bits of an sdist's member) and the system that wrote it (`create_system`, 0
for an sdist)."""

PURE = ("types", "client")


_LOCAL, _CENTRAL, _EOCD = b"PK\x03\x04", b"PK\x01\x02", b"PK\x05\x06"
_ZIP64_LOCATOR = b"PK\x06\x07"
_LOCAL_FIXED = struct.Struct("<4sHHHHHIIIHH")  # signature, version, flags, method, time, date, crc, sizes, lengths
_CENTRAL_FIXED = struct.Struct("<4sHHHHHHIIIHHHHHII")  # as above, then the comment length, disk, attributes, offset
_EOCD_FIXED = struct.Struct("<4sHHHHIIH")
_UTF8_NAME = 0x800  # the only flag a wheel of ours may carry: no encryption, no data descriptor
_BIG = 0xFFFFFFFF


class _Entry(NamedTuple):
    name: bytes
    flags: int
    method: int
    crc: int
    csize: int
    usize: int
    offset: int


def _zip64_values(extra: bytes, wanted: int, name: bytes) -> list[int]:
    """The `wanted` 8-byte values of the zip64 field in `extra`."""
    pos = 0
    while pos + 4 <= len(extra):
        field, size = struct.unpack_from("<HH", extra, pos)
        body = extra[pos + 4 : pos + 4 + size]
        if len(body) != size:
            break
        if field == 1 and size >= 8 * wanted:
            return list(struct.unpack_from(f"<{wanted}Q", body))
        pos += 4 + size
    raise ValueError(f"{name!r} has a size that is not in its zip64 field")


def _resolve(values: tuple[int, int, int], extra: bytes, name: bytes) -> tuple[int, int, int]:
    """The (uncompressed size, compressed size, offset) with the ones that are 0xFFFFFFFF taken from the zip64 field."""
    big = [v for v in values if v == _BIG]
    if not big:
        return values
    real = iter(_zip64_values(extra, len(big), name))
    usize, csize, offset = (next(real) if v == _BIG else v for v in values)
    return usize, csize, offset


def _central_directory(path: Path, data: bytes) -> tuple[list[_Entry], list[tuple[int, int]], int]:
    """The entries of the central directory, the (create_system, external_attr) of each, and where it starts.

    The end record must be the last 22 bytes (one record, no comment) and the central directory
    must fill the space before it."""
    end = len(data) - _EOCD_FIXED.size
    if end < 0 or data[end : end + 4] != _EOCD:
        raise ValueError(f"{path.name}: does not end with the end record of a zip file, with no comment after it")
    _, disk, cd_disk, on_disk, total, cd_size, cd_offset, comment = _EOCD_FIXED.unpack_from(data, end)
    if comment:
        raise ValueError(f"{path.name}: has a comment after its central directory")
    if _ZIP64_LOCATOR in data[max(end - 20, 0) : end] or _BIG in (cd_size, cd_offset) or 0xFFFF in (on_disk, total):
        raise ValueError(f"{path.name}: is a zip64 archive, which a wheel of ours is not")
    if disk or cd_disk or on_disk != total:
        raise ValueError(f"{path.name}: is in more than one part")
    if cd_offset + cd_size != end:
        raise ValueError(f"{path.name}: has data its end record does not account for around its central directory")
    entries: list[_Entry] = []
    systems: list[tuple[int, int]] = []
    pos = cd_offset
    for _ in range(total):
        if pos + _CENTRAL_FIXED.size > end or data[pos : pos + 4] != _CENTRAL:
            raise ValueError(f"{path.name}: its central directory does not hold {total} entries")
        (_, made, _, flags, method, _, _, crc, csize, usize, nlen, elen, clen, disk_no, _, attr, offset) = (
            _CENTRAL_FIXED.unpack_from(data, pos)
        )
        name_at = pos + _CENTRAL_FIXED.size
        name = data[name_at : name_at + nlen]
        extra = data[name_at + nlen : name_at + nlen + elen]
        pos = name_at + nlen + elen + clen
        if pos > end or disk_no:
            raise ValueError(f"{path.name}: its central directory does not hold {total} entries")
        usize, csize, offset = _resolve((usize, csize, offset), extra, name)
        entries.append(_Entry(name, flags, method, crc, csize, usize, offset))
        systems.append((made >> 8, attr))
    if pos != end:
        raise ValueError(f"{path.name}: has data its end record does not account for around its central directory")
    return entries, systems, cd_offset


def _local_entry(path: Path, data: bytes, pos: int, limit: int) -> tuple[_Entry, int]:
    """The local header at `pos`, and where its data starts."""
    if pos + _LOCAL_FIXED.size > limit or data[pos : pos + 4] != _LOCAL:
        raise ValueError(f"{path.name}: has bytes at {pos} that are not an entry of its central directory")
    _, _, flags, method, _, _, crc, csize, usize, nlen, elen = _LOCAL_FIXED.unpack_from(data, pos)
    name_at = pos + _LOCAL_FIXED.size
    name = data[name_at : name_at + nlen]
    extra = data[name_at + nlen : name_at + nlen + elen]
    if _BIG in (usize, csize):  # the zip64 field of a local header holds both sizes
        real_usize, real_csize = _zip64_values(extra, 2, name)
        usize, csize = (real_usize if usize == _BIG else usize), (real_csize if csize == _BIG else csize)
    return _Entry(name, flags, method, crc, csize, usize, pos), name_at + nlen + elen


def check_zip_layout(path: Path, data: bytes) -> None:
    """Refuse an archive that two zip readers could read as two different sets of files.

    A reader that walks the local headers (a streaming one) and one that goes by the central
    directory (zipfile, pip) see the same files only when the archive is what a zip writer makes:
    the entries one after the other from byte 0, each local header saying what the central
    directory says of it (the name, flags, method, CRC and sizes), the central directory right
    after the last of them, and one end record at the very end, without a comment. Bytes before
    an entry or between two, an entry the central directory does not list, a name or a size the
    two disagree on, and a trailing comment are all refused, and so are encryption, a data
    descriptor and a multi-part archive, which our builders never make. Zip64 is read: the binary's
    entry is written with it, the local header marking its sizes and carrying the real ones."""
    entries, _, cd_offset = _central_directory(path, data)
    by_offset = {e.offset: e for e in entries}
    if len(by_offset) != len(entries):
        raise ValueError(f"{path.name}: two of its entries start at the same place")
    pos = 0
    while pos < cd_offset:
        local, start = _local_entry(path, data, pos, cd_offset)
        listed = by_offset.pop(pos, None)
        if listed is None:
            raise ValueError(f"{path.name}: has an entry, {local.name!r}, that its central directory does not list")
        if local != listed:
            raise ValueError(
                f"{path.name}: its entry {listed.name!r} is not the same in its local header and in its central directory"
            )
        if listed.flags & ~_UTF8_NAME or listed.method not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError(f"{path.name}: its entry {listed.name!r} is encrypted, deferred or not stored or deflated")
        pos = start + listed.csize
    if by_offset:
        raise ValueError(f"{path.name}: its central directory lists an entry that is not where it says")
    if pos != cd_offset:
        raise ValueError(f"{path.name}: has data between its last entry and its central directory")


def read_wheel(path: Path) -> Files:
    """Read a wheel. One whose layout two readers could see differently (see check_zip_layout), or
    that holds a name twice, is refused, since installers and this check could each take another file."""
    data = path.read_bytes()
    check_zip_layout(path, data)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            twice = sorted({n for n in names if names.count(n) > 1})
            raise ValueError(f"{path.name}: holds {', '.join(twice)} more than once")
        # The whole external_attr (the file type and the permissions) and the system that wrote it are
        # compared, not only the permission bits: the builders set both the same on every run.
        return {i.filename: (zf.read(i), i.external_attr, i.create_system) for i in infos}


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
            files[member.name] = (handle.read(), member.mode & 0o777, 0)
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
