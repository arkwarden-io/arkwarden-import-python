#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Put one release's version in every package of this repository.

    set_version.py v0.1.0-rc.1     # rewrite the files
    set_version.py --check         # fail if the files don't agree on one version

The packages follow the ArkWarden Import release (lockstep): the binary
packages and the types have its version, and so does the client, which also
needs the types at exactly that version and a binary of the same minor
release (the same lockstep holds for the npm packages, in arkwarden-import-typescript). The files are the ones a person edits, so nothing is generated.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from pkgcommon import ROOT, Version, parse_version

PYPROJECTS = [ROOT / "python" / "types" / "pyproject.toml", ROOT / "python" / "client" / "pyproject.toml"]
INITS = [
    ROOT / "python" / "types" / "src" / "arkwarden_import_types" / "__init__.py",
    ROOT / "python" / "client" / "src" / "arkwarden_import" / "__init__.py",
]


def stamp_pyproject(text: str, v: Version) -> str:
    text = re.sub(r'(?m)^version = "[^"]*"', f'version = "{v.pypi}"', text)
    text = re.sub(r'"arkwarden-import-types==[^"]*"', f'"arkwarden-import-types=={v.pypi}"', text)
    return re.sub(r'"(arkwarden-import-(?:aws|azure|google))~=[^"]*"', rf'"\1~={v.pypi}"', text)


def stamp_init(text: str, v: Version) -> str:
    return re.sub(r'(?m)^__version__ = "[^"]*"', f'__version__ = "{v.pypi}"', text)


def stamp_all(v: Version) -> dict[Path, str]:
    out: dict[Path, str] = {}
    for path in PYPROJECTS:
        out[path] = stamp_pyproject(path.read_text(encoding="utf-8"), v)
    for path in INITS:
        out[path] = stamp_init(path.read_text(encoding="utf-8"), v)
    return out


def current() -> Version:
    match = re.search(r'(?m)^version = "([^"]*)"', PYPROJECTS[0].read_text(encoding="utf-8"))
    assert match
    pypi = match.group(1)
    pre = re.fullmatch(r"(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?", pypi)
    if not pre:
        raise SystemExit(f"cannot read a version from {pypi!r}")
    core, kind, number = pre.groups()
    return parse_version(core if kind is None else f"{core}-{ {'a': 'alpha', 'b': 'beta', 'rc': 'rc'}[kind] }.{number}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version", nargs="?", help="the release, such as v0.1.0 or v0.1.0-rc.1")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check == bool(args.version):
        parser.error("give a version, or --check")
    target = current() if args.check else parse_version(args.version)
    files = stamp_all(target)
    stale = [p for p, text in files.items() if p.read_text(encoding="utf-8") != text]
    if args.check:
        if stale:
            print(
                "these files do not agree on "
                + target.pypi
                + ":\n"
                + "\n".join(f"  {p.relative_to(ROOT)}" for p in stale),
                file=sys.stderr,
            )
            return 1
        print(f"all packages are at {target.pypi}")
        return 0
    for path in stale:
        path.write_text(files[path], encoding="utf-8", newline="\n")
    print(f"set {target.tag}: PyPI {target.pypi}; changed {len(stale)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
