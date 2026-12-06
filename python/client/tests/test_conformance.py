# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""The shared cases (conformance/cases.json), run through the Python client against the real binary.

The same cases run against the binary directly (below) and through the npm client
(arkwarden-import-typescript); each must produce the document of the golden file.
Set ARKWARDEN_IMPORT_BINARY to a binary to run them.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from arkwarden_import import Client, CouldNotRun
from arkwarden_import_types import dump

from .conftest import ROOT

CONFORMANCE = ROOT / "conformance"
CASES = json.loads((CONFORMANCE / "cases.json").read_text())["cases"]
BINARY = os.environ.get("ARKWARDEN_IMPORT_BINARY")

pytestmark = pytest.mark.skipif(not BINARY, reason="ARKWARDEN_IMPORT_BINARY is not set")


@pytest.fixture(autouse=True)
def outside_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the binary as it runs outside CI: in GitHub Actions it names the run in each document."""
    for name in list(os.environ):
        if name == "CI" or name.startswith("GITHUB_"):
            monkeypatch.delenv(name)


def prepare(case: dict[str, Any], tmp_path: Path) -> Path:
    directory = tmp_path / "dir"
    directory.mkdir()
    if case.get("fixture"):
        shutil.copytree(CONFORMANCE / "fixtures" / case["fixture"], directory, dirs_exist_ok=True)
    return directory


def substitute(value: Any, directory: Path) -> Any:
    if isinstance(value, str):
        return value.replace("{dir}", str(directory))
    if isinstance(value, list):
        return [substitute(v, directory) for v in value]
    if isinstance(value, dict):
        return {k: substitute(v, directory) for k, v in value.items()}
    return value


def golden(case: dict[str, Any]) -> dict[str, Any]:
    want = json.loads((CONFORMANCE / case["golden"]).read_text())
    for key in case.get("ignore", []):
        want.pop(key, None)
    return want  # type: ignore[no-any-return]


def without(document: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in document.items() if k not in case.get("ignore", [])}


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_the_binary_itself(case, tmp_path):
    """The reference: the binary, run directly, is what the goldens are made from."""
    directory = prepare(case, tmp_path)
    done = subprocess.run([BINARY or "", *substitute(case["args"], directory)], capture_output=True, text=True)
    assert done.returncode == case["exit"], done.stderr
    if "golden" in case:
        assert without(json.loads(done.stdout), case) == golden(case)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_the_python_client(case, tmp_path):
    directory = prepare(case, tmp_path)
    client = Client("aws", binary=BINARY)
    # options are named as the flags are; the client's are snake_case
    options = {k.replace("-", "_"): v for k, v in substitute(case.get("options", {}), directory).items()}
    method = case["method"]
    if case["exit"] == 2:
        with pytest.raises(CouldNotRun):
            getattr(client, method)(**options)
        return
    result = getattr(client, method)(**options)
    if method == "version":
        document: dict[str, Any] = result.model_dump(mode="json")
    elif method == "report":
        assert result.exit_code == case["exit"]
        document = dump(result.report)
    else:
        assert result.exit_code == case["exit"]
        document = dump(result.document)
    assert without(document, case) == golden(case)
