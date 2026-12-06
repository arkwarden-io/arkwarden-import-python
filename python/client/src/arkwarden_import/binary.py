# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Find the arkwarden-import binary to run."""

from __future__ import annotations

import importlib
import os
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

from .errors import BinaryNotFound
from .options import CLOUDS

BINARY_ENV = "ARKWARDEN_IMPORT_BINARY"
"""A path in this variable beats everything but an explicit `binary=`."""


def installed_clouds() -> list[str]:
    """The clouds whose binary package is installed."""
    found = []
    for cloud in CLOUDS:
        try:
            module = importlib.import_module(f"arkwarden_import_{cloud}")
        except ImportError:
            continue
        if Path(module.binary_path()).is_file():
            found.append(cloud)
    return found


def find_binary(
    cloud: str | None = None,
    *,
    binary: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """The path of the binary to run, in this order: `binary`, ARKWARDEN_IMPORT_BINARY, the
    binary package of `cloud` (or the only one installed, if no cloud is given), and
    `arkwarden-import` on PATH. Raises BinaryNotFound, saying what to install.
    """
    if binary is not None:
        return os.fspath(binary)
    environ = env if env is not None else os.environ
    if environ.get(BINARY_ENV):
        return environ[BINARY_ENV]
    installed = installed_clouds()
    if cloud is not None:
        if cloud in installed:
            module = importlib.import_module(f"arkwarden_import_{cloud}")
            return str(module.binary_path())
    elif len(installed) == 1:
        module = importlib.import_module(f"arkwarden_import_{installed[0]}")
        return str(module.binary_path())
    elif len(installed) > 1:
        raise BinaryNotFound(f"binaries for {', '.join(installed)} are installed: say which cloud to use")
    # Only absolute PATH entries: an empty or relative one is the working directory, or a
    # folder under it, so a binary planted in the repository being imported would run.
    # On Windows shutil.which also looks in the working directory first unless told not to.
    search = os.pathsep.join(
        d for d in (environ.get("PATH") or "").split(os.pathsep) if d and os.path.isabs(d)
    )
    on_path = shutil.which("arkwarden-import", path=search) if search else None
    if on_path and os.path.isabs(on_path):
        return os.path.abspath(on_path)
    wanted = cloud or "aws"
    raise BinaryNotFound(
        f"no arkwarden-import binary found: install one with `pip install 'arkwarden-import[{wanted}]'`, "
        f"put arkwarden-import on PATH, or set {BINARY_ENV}"
    )


def cloud_in(args: Sequence[str]) -> str | None:
    """The cloud an argument list is for, such as `aws` in `discover aws` or `import aws --check`."""
    for arg in args[:2]:
        if arg in CLOUDS:
            return arg
        if arg.startswith("-"):
            break
    return None
