#!/usr/bin/env python3
# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Download the archives of an ArkWarden Import release and check them.

    fetch_release.py --version v0.1.0 --out work/v0.1.0/archives

Downloads the 18 archives, the SHA256SUMS file and its cosign bundle with the
GitHub CLI, then checks:

1. the cosign signature of the checksum file, made keyless by the release
   workflow of arkwarden-io/arkwarden-import (the identity docs/install.md of
   the release gives);
2. every archive against the signed checksums;
3. the build provenance of every archive (`gh attestation verify`, from the release
   workflow only), unless --skip-attestations is given.

It stops at the first failure and leaves nothing it has not checked in --out.
No binary is built here.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pkgcommon import CLOUDS, PLATFORMS, RELEASE_REPO, archive_name, parse_version, sha256_file

IDENTITY = f"https://github.com/{RELEASE_REPO}/.github/workflows/release.yml@refs/heads/main"
ISSUER = "https://token.actions.githubusercontent.com"


def attestation_command(archive: Path, repo: str) -> list[str]:
    """`gh attestation verify` for one archive, accepted only from the release workflow of `repo`.

    --repo alone accepts an attestation made by any workflow of the repository; naming the signer
    workflow means only the release workflow's provenance counts."""
    return [
        "gh",
        "attestation",
        "verify",
        str(archive),
        "--repo",
        repo,
        "--signer-workflow",
        f"{repo}/.github/workflows/release.yml",
    ]


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def read_sums(path: Path) -> dict[str, str]:
    return read_sums_text(path.read_text(encoding="utf-8"))


def read_sums_text(text: str) -> dict[str, str]:
    sums = {}
    for line in text.splitlines():
        digest, _, name = line.strip().partition("  ")
        if digest and name:
            sums[name.lstrip("*")] = digest
    return sums


def check_archives(directory: Path, sums: dict[str, str], wanted: list[str]) -> str | None:
    """Why an archive can't be trusted, or None if each is in the signed checksums and matches."""
    for name in wanted:
        if name not in sums:
            return f"{name} is not in the signed checksums"
        if not (directory / name).is_file():
            return f"{name} was not downloaded"
        if sha256_file(directory / name) != sums[name]:
            return f"{name} does not match the signed checksum"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repo", default=RELEASE_REPO)
    parser.add_argument("--skip-attestations", action="store_true")
    args = parser.parse_args()
    version = parse_version(args.version)
    wanted = [archive_name(version, c, p) for c in CLOUDS for p in PLATFORMS]
    sums_name = f"arkwarden-import_{version.go}_SHA256SUMS"

    with tempfile.TemporaryDirectory(prefix="ak-fetch-") as tmp:
        stage = Path(tmp)
        patterns = [arg for name in [*wanted, sums_name, f"{sums_name}.sigstore.json"] for arg in ("--pattern", name)]
        run(["gh", "release", "download", version.tag, "--repo", args.repo, "--dir", str(stage), *patterns])

        run(
            [
                "cosign",
                "verify-blob",
                "--certificate-identity",
                IDENTITY,
                "--certificate-oidc-issuer",
                ISSUER,
                "--bundle",
                str(stage / f"{sums_name}.sigstore.json"),
                str(stage / sums_name),
            ]
        )
        sums = read_sums(stage / sums_name)
        problem = check_archives(stage, sums, wanted)
        if problem:
            print(problem, file=sys.stderr)
            return 1
        print(f"{len(wanted)} archives match the signed checksums")

        if not args.skip_attestations:
            for name in wanted:
                run(attestation_command(stage / name, args.repo))

        args.out.mkdir(parents=True, exist_ok=True)
        for name in [*wanted, sums_name, f"{sums_name}.sigstore.json"]:
            shutil.move(str(stage / name), args.out / name)
    print(f"verified archives of {version.tag} are in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
