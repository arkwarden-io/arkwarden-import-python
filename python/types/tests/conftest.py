# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CONFORMANCE = ROOT / "conformance"
DOCUMENTS = CONFORMANCE / "documents"
KINDS = [
    "report",
    "selection",
    "verify",
    "drift",
    "drift-decisions",
    "inventory",
    "run",
    "gate",
    "graph",
    "drift-summary",
    "ocsf-inventory",
    "ocsf-findings",
]


def valid_documents() -> list[tuple[str, Path]]:
    return [(kind, path) for kind in KINDS for path in sorted((DOCUMENTS / kind).iterdir())]


def as_data(path: Path):
    text = path.read_text(encoding="utf-8")
    return yaml.safe_load(text) if path.suffix == ".yaml" else json.loads(text)


@pytest.fixture(params=valid_documents(), ids=lambda p: f"{p[0]}/{p[1].name}")
def document(request):
    kind, path = request.param
    return kind, path


def invalid_cases() -> list[dict]:
    return json.loads((CONFORMANCE / "invalid.json").read_text())["cases"]
