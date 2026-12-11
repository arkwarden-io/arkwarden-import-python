# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""`arkwarden-import` as a command: runs the installed binary with the same arguments.

The binary replaces this process (on Windows, it is the child and its exit code is ours), so
signals, the terminal and exit codes behave as they do with the binary itself.
"""

from __future__ import annotations

import os
import subprocess
import sys

from .binary import cloud_in, find_binary
from .errors import ArkWardenImportError

DEPTH_ENV = "ARKWARDEN_IMPORT_LAUNCHER_DEPTH"
"""How many times this command has started itself in a row: it never starts a binary that is not one
(find_binary skips its own entry point), but two environments' commands could find each other."""
MAX_DEPTH = 3


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        binary = find_binary(cloud_in(args))
    except ArkWardenImportError as err:
        print(f"arkwarden-import: {err}", file=sys.stderr)
        return 2
    raw_depth = os.environ.get(DEPTH_ENV) or "0"
    depth = int(raw_depth) if raw_depth.isdigit() else MAX_DEPTH
    if depth >= MAX_DEPTH:
        print(f"arkwarden-import: {binary} starts this command again, not a binary", file=sys.stderr)
        return 2
    os.environ[DEPTH_ENV] = str(depth + 1)
    if sys.platform == "win32":
        try:
            return subprocess.call([binary, *args])
        except KeyboardInterrupt:
            return 130
        except OSError as err:
            print(f"arkwarden-import: cannot run {binary}: {err}", file=sys.stderr)
            return 2
    try:
        os.execv(binary, ["arkwarden-import", *args])  # noqa: S606 (the binary is the point)
    except OSError as err:
        print(f"arkwarden-import: cannot run {binary}: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
