# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""What a command returns: its outcome, its output and the document it wrote, typed."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arkwarden_import_types import Drift, Report, Selection, VerifyResults
from pydantic import BaseModel


class Outcome(enum.Enum):
    """What became of a command that ran (docs/reference/stability.md, "Exit codes").

    Every value but `OK` is a result: the command wrote its output and the document says what it found.
    A command that could not run raises `CouldNotRun` instead.
    """

    OK = "ok"
    """Exit 0: it did what it was asked, and nothing it found is left over."""
    INCOMPLETE = "incomplete"
    """Exit 1: it ran and its result is incomplete (an import that left something out, a failed check)."""
    PARTIAL = "partial"
    """Exit 3: an import with `allow_partial` could not import something, and the output has the rest."""
    DRIFT = "drift"
    """Exit 4: drift is left (drift with `detailed_exitcode`)."""
    REJECTED = "rejected"
    """Exit 5: a change drift was told to accept failed verification, so its edit was not written."""
    INTERRUPTED = "interrupted"
    """Exit 130 or 143: it was interrupted or terminated."""


EXIT_OUTCOMES: dict[int, Outcome] = {
    0: Outcome.OK,
    1: Outcome.INCOMPLETE,
    3: Outcome.PARTIAL,
    4: Outcome.DRIFT,
    5: Outcome.REJECTED,
    130: Outcome.INTERRUPTED,
    143: Outcome.INTERRUPTED,
}


@dataclass(frozen=True, kw_only=True)
class Result:
    """A finished command."""

    outcome: Outcome
    exit_code: int
    argv: tuple[str, ...]
    """The arguments the binary was run with, without the program."""
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.outcome is Outcome.OK


@dataclass(frozen=True, kw_only=True)
class ImportResult(Result):
    report: Report | None
    """The import report; None if the import was interrupted before it wrote one, or was asked only to
    check the settings or print the accounts."""


@dataclass(frozen=True, kw_only=True)
class DiscoverResult(Result):
    summary: dict[str, Any] | None
    """The summary `discover --format json` prints, by what manages the resources. It has no schema file yet."""
    selection_path: Path | None
    selection: Selection | None
    """The selection file this run of discover wrote, read; None if it wrote none."""


@dataclass(frozen=True, kw_only=True)
class DriftResult(Result):
    drift: Drift | None


@dataclass(frozen=True, kw_only=True)
class VerifyResult(Result):
    roots: VerifyResults | None
    """One entry for each root checked."""


@dataclass(frozen=True, kw_only=True)
class ReportResult(Result):
    report: Report


@dataclass(frozen=True, kw_only=True)
class ExportResult(Result):
    kind: str
    document: BaseModel
    """The model of the document the schema names (an `Inventory` for `inventory`, and so on)."""
