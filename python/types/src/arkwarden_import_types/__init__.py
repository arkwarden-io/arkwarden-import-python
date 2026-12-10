# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Typed models and validators for the JSON documents ArkWarden Import writes.

    from arkwarden_import_types import parse, validate

    report = parse("report", open("_reports/report.json").read())
    report.totals.imported
    validate("report", text)          # strict: checks the JSON Schema

The models are generated from the JSON Schemas of an ArkWarden Import release.
"""

from .documents import KINDS, DocumentError, Kind, dump, dumps, parse, schema, validate
from .models import (
    Drift,
    DriftDecisions,
    DriftSummary,
    Estate,
    Gate,
    Graph,
    Inventory,
    OcsfFindings,
    OcsfInventory,
    PolicyInput,
    Report,
    Run,
    Selection,
    VerifyResults,
)
from .version import EngineRange, EngineSupport, VersionInfo

__version__ = "0.1.0"

__all__ = [
    "KINDS",
    "DocumentError",
    "Drift",
    "DriftDecisions",
    "DriftSummary",
    "EngineRange",
    "EngineSupport",
    "Estate",
    "Gate",
    "Graph",
    "Inventory",
    "Kind",
    "OcsfFindings",
    "OcsfInventory",
    "PolicyInput",
    "Report",
    "Run",
    "Selection",
    "VerifyResults",
    "VersionInfo",
    "__version__",
    "dump",
    "dumps",
    "parse",
    "schema",
    "validate",
]
