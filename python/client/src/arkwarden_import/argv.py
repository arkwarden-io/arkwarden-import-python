# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Build the arguments of a command from options, checked against the contract."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from .options import FLAGS


def _csv(item: str) -> str:
    """One element of a string-slice flag, as pflag reads it (a CSV record)."""
    if any(c in item for c in ',"\r\n'):
        return '"' + item.replace('"', '""') + '"'
    return item


def _text(name: str, value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, os.PathLike):
        return str(os.fspath(value))
    raise TypeError(f"option {name!r} is a string, not {type(value).__name__}")


def flag_args(path: str, options: Mapping[str, Any]) -> list[str]:
    """The `--flag=value` arguments for the options of a command, in the order given.

    Raises TypeError for an option the command doesn't have, or of the wrong type.
    """
    try:
        known = FLAGS[path]
    except KeyError:
        raise ValueError(f"unknown command {path!r}") from None
    args: list[str] = []
    for key, value in options.items():
        if value is None:
            continue
        try:
            flag, kind = known[key]
        except KeyError:
            raise TypeError(f"`{path}` has no option {key!r}") from None
        if kind == "bool":
            if not isinstance(value, bool):
                raise TypeError(f"option {key!r} is a bool, not {type(value).__name__}")
            args.append(f"--{flag}={'true' if value else 'false'}")
        elif kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"option {key!r} is an int, not {type(value).__name__}")
            args.append(f"--{flag}={value}")
        elif kind == "float64":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"option {key!r} is a number, not {type(value).__name__}")
            args.append(f"--{flag}={value}")
        elif kind in ("stringSlice", "stringArray"):
            if isinstance(value, (str, bytes)) or not hasattr(value, "__iter__"):
                raise TypeError(f"option {key!r} is a list of strings, not {type(value).__name__}")
            for item in value:
                text = _text(key, item)
                args.append(f"--{flag}={_csv(text) if kind == 'stringSlice' else text}")
        else:  # string, duration, file, rule
            args.append(f"--{flag}={_text(key, value)}")
    return args


def build_argv(path: str, options: Mapping[str, Any]) -> list[str]:
    """The arguments (without the program) of a command path such as "discover aws"."""
    return [*path.split(" "), *flag_args(path, options)]
