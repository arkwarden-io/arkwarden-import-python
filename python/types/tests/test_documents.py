# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json

import pytest
from arkwarden_import_types import KINDS, DocumentError, VersionInfo, dump, dumps, parse, schema, validate
from arkwarden_import_types.documents import _load

from .conftest import CONFORMANCE, DOCUMENTS, ROOT, as_data, invalid_cases


def test_every_document_parses_validates_and_round_trips(document):
    kind, path = document
    text = path.read_text(encoding="utf-8")
    model = parse(kind, text)
    validate(kind, text)
    assert dump(model) == as_data(path)  # parse then dump equals the input
    validate(kind, model)  # a model validates too


def test_a_parsed_document_can_be_written_and_read_again(document):
    kind, path = document
    model = parse(kind, path.read_text(encoding="utf-8"))
    again = parse(kind, dumps(kind, model))
    assert dump(again) == as_data(path)


def test_the_schemas_in_the_package_are_the_release_s():
    for kind in KINDS:
        stem = {"report": "report-v1"}.get(kind) or f"{kind}-v1"
        released = json.loads((ROOT / "upstream" / "schemas" / f"{stem}.schema.json").read_text())
        assert schema(kind) == released


def test_every_schema_of_the_release_has_a_kind():
    released = sorted(
        p.name.removesuffix("-v1.schema.json") for p in (ROOT / "upstream" / "schemas").glob("*.schema.json")
    )
    assert released == sorted(KINDS)


@pytest.mark.parametrize("case", invalid_cases(), ids=lambda c: c["file"])
def test_invalid_documents(case):
    text = (DOCUMENTS / case["file"]).read_text(encoding="utf-8")
    with pytest.raises(DocumentError):
        validate(case["kind"], text)  # strict rejects every one
    if case["lenient_ok"]:
        parse(case["kind"], text)  # reading is lenient
    else:
        with pytest.raises(DocumentError):
            parse(case["kind"], text)


def test_writing_checks_the_document_first():
    model = parse("gate", (DOCUMENTS / "gate" / "full.json").read_text())
    model.checks[0].reason_codes.append("a_new_reason")  # a value the schema doesn't list
    with pytest.raises(DocumentError):
        dumps("gate", model)


def test_what_a_reader_does_not_know_is_kept_out_of_what_it_writes():
    text = (DOCUMENTS / "invalid" / "report-unknown-key.json").read_text()
    written = json.loads(dumps("report", parse("report", text)))
    assert "added_by_a_newer_release" not in written


def test_text_that_isnt_json_is_a_document_error():
    with pytest.raises(DocumentError):
        parse("report", "{not json")


def test_an_unknown_kind_is_a_value_error():
    with pytest.raises(ValueError, match="unknown kind"):
        parse("nope", "{}")  # type: ignore[call-overload]


def test_yaml_is_read_as_the_go_side_reads_it():
    loaded = _load("selection", "version: 1\nresources:\n  - {type: aws_s3_bucket, id: yes, name: 2026-12-01}\n")
    resource = loaded["resources"][0]
    assert resource["id"] == "yes" and resource["name"] == "2026-12-01"
    assert _load("selection", "version: 1\ndefaults: {include: true}\n")["defaults"]["include"] is True


def test_version_info():
    info = VersionInfo.model_validate_json((DOCUMENTS / "version" / "aws.json").read_text())
    assert info.contract == 1 and info.cloud == ["aws"] and info.engine_support.terraform.minimum


def test_the_conformance_documents_are_all_the_ones_there_are():
    kinds = {p.name for p in DOCUMENTS.iterdir()}
    assert kinds | {"estate", "policy-input"} == set(KINDS) | {"invalid", "version"}
    assert CONFORMANCE.is_dir()


def _access():
    return json.loads((DOCUMENTS / "graph" / "access.json").read_text())


def test_a_graph_reads_principal_nodes_and_access_edges():
    graph = parse("graph", json.dumps(_access()))
    assert any(n.kind == "principal" for n in graph.nodes)
    assert any(e.kind == "can_read" and e.basis and e.confidence for e in graph.edges)


def test_a_resource_node_needs_an_account_but_a_principal_does_not():
    doc = _access()
    assert all("account" not in n for n in doc["nodes"] if n["kind"] == "principal")
    del next(n for n in doc["nodes"] if n["kind"] == "resource")["account"]
    with pytest.raises(DocumentError):
        validate("graph", json.dumps(doc))


@pytest.mark.parametrize("missing", ["basis", "confidence"])
def test_an_access_edge_says_why_it_exists_and_how_sure_the_producer_is(missing):
    doc = _access()
    del doc["edges"][0][missing]
    with pytest.raises(DocumentError):
        validate("graph", json.dumps(doc))


def test_an_edge_kind_the_schema_does_not_list_is_refused():
    doc = _access()
    doc["edges"][0]["kind"] = "can_delete"
    with pytest.raises(DocumentError):
        validate("graph", json.dumps(doc))


def test_the_report_carries_the_names_section():
    report = parse("report", (DOCUMENTS / "report" / "full.json").read_text())
    names = report.names
    assert names is not None and names.pattern == "{workload}-{env}" and names.presets == ["azure-caf"]
    cloud = names.clouds[0]
    assert (cloud.cloud, cloud.imported, cloud.judged, cloud.not_judged) == ("aws", 2, 1, 1)
    assert (cloud.convention_judged, cloud.convention_not_judged) == (2, 0)
    assert names.invalid[0].reasons and names.invalid[0].address == "aws_s3_bucket.logs"
    assert names.off_convention[0].problem.startswith("doesn't follow the convention")


def test_a_report_without_names_reads_as_none():
    assert parse("report", (DOCUMENTS / "report" / "empty.json").read_text()).names is None


def test_the_selection_carries_the_naming_block():
    selection = parse("selection", (DOCUMENTS / "selection" / "full.yaml").read_text())
    naming = selection.naming
    assert naming is not None and naming.pattern == "{abbr}-{workload}-{env}-{region}-{instance}"
    assert naming.preset == ["azure-caf"] and naming.env == ["dev", "prod"]
    assert naming.regions == {"uksouth": "uks"} and naming.exempt == ["azurerm_resource_group.legacy_*"]


def test_a_null_list_in_the_names_section_is_rejected_even_when_reading():
    text = (DOCUMENTS / "invalid" / "report-null-names-list.json").read_text()
    with pytest.raises(DocumentError) as strict:
        validate("report", text)
    assert any("names" in line for line in strict.value.errors)
    with pytest.raises(DocumentError):
        parse("report", text)


def test_an_estate_ranking_and_a_policy_input_parse_and_validate():
    counts = {
        "listed": 0,
        "managed": 0,
        "other_iac": 0,
        "unmanaged": 0,
        "cloud_managed": 0,
        "excluded": 0,
        "coverage_percent": 0.0,
    }
    estate = {
        "schema_version": 1,
        "totals": counts,
        "unmanaged_by_tier": {"critical": 0, "high": 0, "medium": 0, "low": 0},
        "scopes": [],
        "unmanaged_by_type": [],
        "ranking": [],
    }
    policy_input = {
        "version": 1,
        "resource": {
            "key": "aws/123456789012/eu-west-2/aws_s3_bucket/logs",
            "provider": "aws",
            "scope": "aws/123456789012/eu-west-2",
            "type": "aws_s3_bucket",
            "id": "logs",
            "name": "logs",
            "service": "s3",
            "tags": {},
            "reason": "",
            "include": True,
            "unread": [],
        },
    }
    for kind, document in (("estate", estate), ("policy-input", policy_input)):
        validate(kind, document)
        assert dump(parse(kind, json.dumps(document))) == document


def _estate(coverage_percent):
    counts = {"listed": 0, "managed": 0, "other_iac": 0, "unmanaged": 0, "cloud_managed": 0, "excluded": 0}
    tiers = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    return {
        "schema_version": 1,
        "totals": {**counts, "coverage_percent": coverage_percent},
        "unmanaged_by_tier": tiers,
        "scopes": [
            {
                "scope": "aws:123456789012:eu-west-2",
                **counts,
                "coverage_percent": coverage_percent,
                "unmanaged_by_tier": tiers,
                "listing": {"status": "complete"},
            }
        ],
        "unmanaged_by_type": [],
        "ranking": [],
    }


def test_a_required_key_that_is_null_is_written():
    # coverage_percent is required and may be null (nothing was listed)
    data = _estate(None)
    model = parse("estate", data)
    assert model.totals.coverage_percent is None
    assert dump(model) == data  # the null keys are kept, in the totals and in each scope
    text = dumps("estate", model)  # strict: the keys are required
    assert json.loads(text)["totals"]["coverage_percent"] is None
    assert dump(parse("estate", text)) == data
    assert dump(parse("estate", _estate(12.5)))["totals"]["coverage_percent"] == 12.5


def test_an_optional_key_that_is_none_is_left_out():
    model = parse("estate", _estate(None))
    assert model.scopes[0].listing.unlisted_types is None
    assert "unlisted_types" not in dump(model)["scopes"][0]["listing"]
    assert "unlisted_types" not in json.loads(dumps("estate", model))["scopes"][0]["listing"]


def test_dump_changes_nothing_else_in_the_conformance_documents(document):
    kind, path = document
    model = parse(kind, path.read_text(encoding="utf-8"))
    assert dump(model) == model.model_dump(mode="json", exclude_none=True, by_alias=True)
