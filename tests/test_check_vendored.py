# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""scripts/check-vendored, against a local stand-in for a checkout of arkwarden-import."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from conftest import SCRIPTS

CONTRACT = "internal/cli/testdata/cli_contract.golden.json"


def load():
    loader = importlib.machinery.SourceFileLoader("check_vendored", str(SCRIPTS / "check-vendored"))
    spec = importlib.util.spec_from_loader("check_vendored", loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up here
    loader.exec_module(module)
    return module


check_vendored = load()


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def pair(tmp_path):
    """A canonical checkout and a repository that vendors it, in step."""
    canon, here = tmp_path / "canon", tmp_path / "here"
    files = {
        "schemas/report-v1.schema.json": '{"a": 1}\n',
        "schemas/gate-v1.schema.json": '{"b": 2}\n',
        "schemas/embed.go": "package schemas\n",
        "schemas/ocsf/other.schema.json": "{}\n",
        CONTRACT: "[]\n",
        "conformance/cases.json": '{"cases": []}\n',
        "conformance/documents/report/full.json": "{}\n",
    }
    write(canon, files)
    write(
        here,
        {
            "upstream/schemas/report-v1.schema.json": files["schemas/report-v1.schema.json"],
            "upstream/schemas/gate-v1.schema.json": files["schemas/gate-v1.schema.json"],
            "upstream/contract.json": files[CONTRACT],
            "conformance/cases.json": files["conformance/cases.json"],
            "conformance/documents/report/full.json": files["conformance/documents/report/full.json"],
        },
    )
    sums = {
        name: hashlib.sha256((here / "upstream" / name).read_bytes()).hexdigest()
        for name in ("contract.json", "schemas/report-v1.schema.json", "schemas/gate-v1.schema.json")
    }
    write(here, {"upstream/UPSTREAM.json": json.dumps({"files": sums})})
    return canon, here


def run(pair, capsys) -> tuple[int, str]:
    canon, here = pair
    code = check_vendored.main(["--checkout", str(canon), "--root", str(here)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_files_that_are_the_same_pass(pair, capsys):
    code, out = run(pair, capsys)
    assert code == 0, out
    assert "5 vendored files match" in out


def test_a_changed_byte_fails(pair, capsys):
    _, here = pair
    (here / "conformance/documents/report/full.json").write_text("{ }\n")
    code, out = run(pair, capsys)
    assert code == 1 and "conformance/documents/report/full.json: differs" in out


def test_a_changed_schema_fails_even_when_upstream_json_was_updated_with_it(pair, capsys):
    _, here = pair
    path = here / "upstream/schemas/report-v1.schema.json"
    path.write_text('{"a": 2}\n')
    meta = here / "upstream/UPSTREAM.json"
    data = json.loads(meta.read_text())
    data["files"]["schemas/report-v1.schema.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
    meta.write_text(json.dumps(data))
    code, out = run(pair, capsys)
    assert code == 1 and "upstream/schemas/report-v1.schema.json: differs" in out


def test_a_schema_that_is_missing_here_fails(pair, capsys):
    _, here = pair
    (here / "upstream/schemas/gate-v1.schema.json").unlink()
    code, out = run(pair, capsys)
    assert code == 1 and "upstream/schemas/gate-v1.schema.json: missing here" in out


def test_a_file_that_is_not_upstream_fails(pair, capsys):
    _, here = pair
    write(here, {"conformance/extra.json": "{}\n"})
    code, out = run(pair, capsys)
    assert code == 1 and "conformance/extra.json: not in" in out


def test_other_files_in_the_canonical_schemas_directory_are_not_schemas_to_vendor(pair, capsys):
    code, out = run(pair, capsys)
    assert code == 0 and "embed.go" not in out and "other.schema.json" not in out


def test_the_contract_is_compared(pair, capsys):
    canon, _ = pair
    (canon / CONTRACT).write_text("[1]\n")
    code, out = run(pair, capsys)
    assert code == 1 and "upstream/contract.json: differs" in out


def test_a_hash_in_upstream_json_that_is_not_the_file_fails(pair, capsys):
    _, here = pair
    meta = here / "upstream/UPSTREAM.json"
    data = json.loads(meta.read_text())
    data["files"]["contract.json"] = "0" * 64
    meta.write_text(json.dumps(data))
    code, out = run(pair, capsys)
    assert code == 1 and "upstream/contract.json: its sha256 is not" in out


def test_conformance_that_upstream_does_not_have_yet_is_noted_not_failed(pair, capsys):
    canon, _ = pair
    for path in sorted((canon / "conformance").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    (canon / "conformance").rmdir()
    code, out = run(pair, capsys)
    assert code == 0 and "does not exist" in out
