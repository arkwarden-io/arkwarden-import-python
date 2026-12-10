# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""Read, check and write the documents ArkWarden Import produces.

Reading is lenient and writing is strict (docs/reference/stability.md): a
document of a newer release of the same version may have a key this release of
the models doesn't know, or a value an enum has gained, and `parse` takes it.
`validate` checks a document against the JSON Schema and rejects both.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any, Literal, TypeAlias, overload

import yaml
from jsonschema import Draft202012Validator
from pydantic import BaseModel, RootModel, ValidationError
from pydantic_core import to_jsonable_python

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

__all__ = ["KINDS", "DocumentError", "Kind", "dump", "dumps", "parse", "schema", "validate"]

Kind: TypeAlias = Literal[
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
    "estate",
    "policy-input",
]

# kind -> (model, schema file, written as YAML)
_KINDS: dict[str, tuple[type[BaseModel], str, bool]] = {
    "report": (Report, "report-v1.schema.json", False),
    "selection": (Selection, "selection-v1.schema.json", True),
    "verify": (VerifyResults, "verify-v1.schema.json", False),
    "drift": (Drift, "drift-v1.schema.json", False),
    "drift-decisions": (DriftDecisions, "drift-decisions-v1.schema.json", True),
    "inventory": (Inventory, "inventory-v1.schema.json", False),
    "run": (Run, "run-v1.schema.json", False),
    "gate": (Gate, "gate-v1.schema.json", False),
    "graph": (Graph, "graph-v1.schema.json", False),
    "drift-summary": (DriftSummary, "drift-summary-v1.schema.json", False),
    "ocsf-inventory": (OcsfInventory, "ocsf-inventory-v1.schema.json", False),
    "ocsf-findings": (OcsfFindings, "ocsf-findings-v1.schema.json", False),
    "estate": (Estate, "estate-v1.schema.json", False),
    "policy-input": (PolicyInput, "policy-input-v1.schema.json", False),
}

KINDS: tuple[str, ...] = tuple(_KINDS)
"""Every kind of document, by the name `arkwarden-import export --schema` uses
where it has one."""


class DocumentError(ValueError):
    """A document that isn't what its kind says. `errors` has one line for each problem."""

    def __init__(self, kind: str, errors: list[str]) -> None:
        self.kind = kind
        self.errors = errors
        super().__init__(f"not a valid {kind} document: " + "; ".join(errors[:5]) + (" ..." if len(errors) > 5 else ""))


class _Yaml12Loader(yaml.SafeLoader):
    """YAML as the Go side reads it: only true and false are booleans, and a
    date stays a string, so `name: yes` and `since: 2026-12-01` read the same."""


_Yaml12Loader.yaml_implicit_resolvers = {
    first: [
        (tag, regexp)
        for tag, regexp in resolvers
        if tag not in ("tag:yaml.org,2002:bool", "tag:yaml.org,2002:timestamp")
    ]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
import re  # noqa: E402

_Yaml12Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)


def _load(kind: str, data: str | bytes | bytearray | Any) -> Any:
    if not isinstance(data, (str, bytes, bytearray)):
        return data
    text = data.decode("utf-8") if not isinstance(data, str) else data
    try:
        if _KINDS[kind][2]:
            return yaml.load(text, Loader=_Yaml12Loader)  # noqa: S506 (a safe loader)
        return json.loads(text)
    except (json.JSONDecodeError, yaml.YAMLError) as err:
        raise DocumentError(kind, [str(err)]) from err


def _known(kind: str) -> tuple[type[BaseModel], str, bool]:
    try:
        return _KINDS[kind]
    except KeyError:
        raise ValueError(f"unknown kind of document {kind!r}: one of {', '.join(KINDS)}") from None


@overload
def parse(kind: Literal["report"], data: Any) -> Report: ...
@overload
def parse(kind: Literal["selection"], data: Any) -> Selection: ...
@overload
def parse(kind: Literal["verify"], data: Any) -> VerifyResults: ...
@overload
def parse(kind: Literal["drift"], data: Any) -> Drift: ...
@overload
def parse(kind: Literal["drift-decisions"], data: Any) -> DriftDecisions: ...
@overload
def parse(kind: Literal["inventory"], data: Any) -> Inventory: ...
@overload
def parse(kind: Literal["run"], data: Any) -> Run: ...
@overload
def parse(kind: Literal["gate"], data: Any) -> Gate: ...
@overload
def parse(kind: Literal["graph"], data: Any) -> Graph: ...
@overload
def parse(kind: Literal["drift-summary"], data: Any) -> DriftSummary: ...
@overload
def parse(kind: Literal["ocsf-inventory"], data: Any) -> OcsfInventory: ...
@overload
def parse(kind: Literal["ocsf-findings"], data: Any) -> OcsfFindings: ...
def parse(kind: str, data: Any) -> Any:
    """Read a document into its model: the text of the file (JSON, or YAML for
    a selection file or a decisions file), or what json.loads made of it.

    Lenient: keys the model doesn't know are dropped, and an enum may have a
    value the model doesn't list. A missing key, or a value of the wrong type, raises DocumentError.
    """
    model = _known(kind)[0]
    try:
        return model.model_validate(_load(kind, data), strict=True)
    except ValidationError as err:
        raise DocumentError(
            kind, [f"{'.'.join(map(str, e['loc'])) or '(document)'}: {e['msg']}" for e in err.errors()]
        ) from err


@cache
def schema(kind: str) -> dict[str, Any]:
    """The JSON Schema of a kind of document, as the release published it."""
    file = _known(kind)[1]
    text = (resources.files("arkwarden_import_types") / "schemas" / file).read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(text)
    return loaded


@cache
def _validator(kind: str) -> Draft202012Validator:
    return Draft202012Validator(schema(kind))


def validate(kind: str, data: Any) -> None:
    """Check a document, as text, as what json.loads made of it or as a model,
    against its JSON Schema. Strict: a key or an enum value the schema doesn't
    list is an error. Raises DocumentError."""
    value = dump(data) if isinstance(data, BaseModel) else _load(kind, data)
    found = sorted(_validator(kind).iter_errors(value), key=lambda e: list(map(str, e.absolute_path)))
    if found:
        raise DocumentError(
            kind, [f"{'/'.join(map(str, e.absolute_path)) or '(document)'}: {e.message[:200]}" for e in found]
        )


def _data(value: Any) -> Any:
    """One value as JSON data. A key whose field is required is always written,
    null included (the schema lists it as required but nullable); an optional
    field that is None is left out, and so is a None in a map."""
    if isinstance(value, RootModel):
        return _data(value.root)
    if isinstance(value, BaseModel):
        out: dict[str, Any] = {}
        for name, field in type(value).model_fields.items():
            item = getattr(value, name)
            if item is None and not field.is_required():
                continue
            out[field.serialization_alias or field.alias or name] = _data(item)
        return out
    if isinstance(value, (list, tuple)):
        return [_data(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _data(item) for key, item in value.items() if item is not None}
    return to_jsonable_python(value)


def dump(model: BaseModel) -> Any:
    """A model as JSON data (dicts, lists and scalars), the way the Go side
    writes it: every key the schema requires, a null one too, and the optional
    keys that are set."""
    return _data(model)


def dumps(kind: str, model: BaseModel) -> str:
    """The text of a document: JSON, or YAML for a selection or a decisions
    file. Strict: the document is checked against its schema first, and
    DocumentError says what is wrong with it. YAML comments are not kept."""
    data = dump(model)
    validate(kind, data)
    if _known(kind)[2]:
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
