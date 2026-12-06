#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Copy the JSON Schemas and the command contract of an ArkWarden Import
release (or checkout) into upstream/, the one place the generators read.

    sync_upstream.py --checkout ~/projects/arkwarden/arkwarden-import
    sync_upstream.py --release v0.1.0          # needs the GitHub CLI

A release publishes the schemas and `contract.json` as signed assets, so
--release is the way the packages are built. --checkout reads the same files
from a source tree, for work before a release exists.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM = ROOT / "upstream"
REPO = "arkwarden-io/arkwarden-import"
CONTRACT_IN_TREE = Path("internal/cli/testdata/cli_contract.golden.json")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect_checkout(checkout: Path, into: Path) -> dict:
    for schema in sorted((checkout / "schemas").glob("*.schema.json")):
        shutil.copy2(schema, into / schema.name)
    shutil.copy2(checkout / CONTRACT_IN_TREE, into / "contract.json")
    commit = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return {"source": "checkout", "commit": commit}


def collect_release(tag: str, into: Path) -> dict:
    subprocess.run(
        [
            "gh",
            "release",
            "download",
            tag,
            "--repo",
            REPO,
            "--dir",
            str(into),
            "--pattern",
            "*.schema.json",
            "--pattern",
            "contract.json",
        ],
        check=True,
    )
    return {"source": "release", "tag": tag}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--checkout", type=Path)
    source.add_argument("--release")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp)
        origin = (
            collect_checkout(args.checkout.expanduser(), staged)
            if args.checkout
            else collect_release(args.release, staged)
        )
        schemas = sorted(staged.glob("*.schema.json"))
        if not schemas or not (staged / "contract.json").exists():
            print("no schemas or no contract.json found", file=sys.stderr)
            return 1
        for old in (UPSTREAM / "schemas").glob("*.schema.json"):
            old.unlink()
        (UPSTREAM / "schemas").mkdir(parents=True, exist_ok=True)
        for schema in schemas:
            shutil.copy2(schema, UPSTREAM / "schemas" / schema.name)
        shutil.copy2(staged / "contract.json", UPSTREAM / "contract.json")

    origin["files"] = {
        p.relative_to(UPSTREAM).as_posix(): sha256(p)
        for p in sorted(UPSTREAM.rglob("*.json"))
        if p.name != "UPSTREAM.json"
    }
    (UPSTREAM / "UPSTREAM.json").write_text(json.dumps(origin, indent=2) + "\n")
    print(f"synced {len(schemas)} schemas and contract.json ({origin['source']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
