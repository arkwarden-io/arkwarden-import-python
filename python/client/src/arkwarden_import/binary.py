# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Find the arkwarden-import binary to run."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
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


def _anchored(path: str, base: str | os.PathLike[str] | None) -> str:
    """A path with a directory in it, made absolute against `base` (the current directory if none).

    Commands run in the client's `cwd`, which can be the repository being imported, and a relative
    path would be looked up there. A bare name is left alone: `_named` looks it up on PATH.
    """
    if os.sep not in path and (os.altsep is None or os.altsep not in path):
        return path
    return os.path.normpath(os.path.join(base if base is not None else os.getcwd(), path))


def _is_own_entry_point(path: str) -> bool:
    """Whether a file named arkwarden-import is the command this package installs (pip writes it
    next to the other scripts), which would only run this code again, and not a binary."""
    real = os.path.realpath(path)
    if sys.argv and sys.argv[0] and real == os.path.realpath(sys.argv[0]):
        return True
    try:
        # The script, or the launcher on Windows (which carries it), is small; a binary is not.
        if os.path.getsize(real) < (1 << 20):
            with open(real, "rb") as handle:
                return b"arkwarden_import" in handle.read()
    except OSError:
        pass
    return False


def _in_directory(directory: str, name: str, environ: Mapping[str, str]) -> str | None:
    """The program `name` in `directory` and nowhere else.

    shutil.which is given the whole path: on Windows it searches the working directory before the
    `path` it is given, and a file there would hide the one in `directory`. Python 3.11 adds no
    extension to such a path, so Windows' extensions are added here.
    """
    target = os.path.join(directory, name)
    targets = [target]
    if sys.platform == "win32":
        extensions = [e for e in (environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if e]
        if os.path.splitext(name)[1].upper() not in (e.upper() for e in extensions):
            targets = [target + extension for extension in extensions]
    return next((found for found in map(shutil.which, targets) if found), None)


def _on_path(name: str, environ: Mapping[str, str]) -> str | None:
    """The first binary called `name` in an absolute entry of PATH, skipping this package's own command.

    Only absolute PATH entries: an empty or relative one is the working directory, or a folder
    under it, so a binary planted in the repository being imported would run.
    """
    for directory in (environ.get("PATH") or "").split(os.pathsep):
        if not directory or not os.path.isabs(directory):
            continue
        found = _in_directory(directory, name, environ)
        if found and not _is_own_entry_point(found):
            return os.path.abspath(found)
    return None


def _named(value: str, environ: Mapping[str, str], base: str | os.PathLike[str] | None) -> str:
    """The binary that `binary=` or the variable names, as an absolute path. A bare name is
    resolved here: Windows would otherwise look for it in the working directory before PATH."""
    path = _anchored(value, base)
    if os.path.isabs(path):
        return path
    found = _on_path(path, environ)
    if found is None:
        raise BinaryNotFound(
            f"no {path!r} in the absolute directories of PATH: give the binary's path in `binary` or {BINARY_ENV}"
        )
    return found


def find_binary(
    cloud: str | None = None,
    *,
    binary: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    base: str | os.PathLike[str] | None = None,
) -> str:
    """The path of the binary to run, in this order: `binary`, ARKWARDEN_IMPORT_BINARY, the
    binary package of `cloud` (or the only one installed, if no cloud is given), and
    `arkwarden-import` on PATH (never this package's own command). Raises BinaryNotFound, saying
    what to install. A relative path in `binary` or the variable is relative to `base`, which is
    the current directory unless given; a bare name there is looked up on PATH, as below.
    """
    environ = env if env is not None else os.environ
    if binary is not None:
        return _named(os.fspath(binary), environ, base)
    if environ.get(BINARY_ENV):
        return _named(environ[BINARY_ENV], environ, base)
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
    # The command this package installs has the same name: it is skipped, and the search goes on.
    on_path = _on_path("arkwarden-import", environ)
    if on_path:
        return on_path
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
