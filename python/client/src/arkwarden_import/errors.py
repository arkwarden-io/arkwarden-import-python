# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""What can go wrong when running ArkWarden Import from code.

A command that ran and found something (an incomplete import, drift) is a
result, not an error: see `Outcome`. Only a command that could not run raises.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class ArkWardenImportError(Exception):
    """Every error of this package is one."""


class BinaryNotFound(ArkWardenImportError):
    """There is no arkwarden-import binary to run."""


class UnsupportedContract(ArkWardenImportError):
    """The binary speaks another version of the contract than this client does."""

    def __init__(self, binary: str, found: object, supported: Sequence[int]) -> None:
        self.binary = binary
        self.found = found
        self.supported = tuple(supported)
        super().__init__(
            f"{binary} speaks contract {found!r}, and this client supports {', '.join(map(str, supported))}: "
            "install the release of arkwarden-import and of this package that go together"
        )


class CommandFailed(ArkWardenImportError):
    """A command ended in a way that is not one of its results."""

    def __init__(self, message: str, *, argv: Sequence[str], exit_code: int, stdout: str, stderr: str) -> None:
        self.argv = tuple(argv)
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        tail = "\n".join(stderr.strip().splitlines()[-5:])
        super().__init__(f"{message} (exit {exit_code}){': ' + tail if tail else ''}")


class CouldNotRun(CommandFailed):
    """The command exited with 2: no credentials, no Terraform, a flag it rejects, or another
    error before or while it ran. Its output may be missing, or an earlier run's.

    `drift` and `verify` also exit with 2 when some root could not be checked, and still write the
    document for the others: `document` has it (a `Drift` or `VerifyResults`), and is None when the
    command printed none, or one that is not that document."""

    def __init__(
        self, message: str, *, argv: Sequence[str], exit_code: int, stdout: str, stderr: str, document: Any = None
    ) -> None:
        super().__init__(message, argv=argv, exit_code=exit_code, stdout=stdout, stderr=stderr)
        self.document = document


class UnexpectedExit(CommandFailed):
    """An exit code the command is not documented to have."""


class InvalidOutput(CommandFailed):
    """The command ran, but what it wrote is not the document it should have."""
