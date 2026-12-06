# arkwarden-import-types

Typed models and validators for the JSON documents [ArkWarden Import](https://github.com/arkwarden-io/arkwarden-import) writes: the import report, the selection file, the verify results, the drift report and decisions, and the documents `arkwarden-import export` makes.

```python
from arkwarden_import_types import parse, validate

text = open("infrastructure/_reports/report.json").read()
report = parse("report", text)  # a pydantic model; keys it doesn't know are ignored
print(report.totals.imported)
validate("report", text)  # strict: checks the JSON Schema of the release
```

- **Lenient to read, strict to write.** `parse` ignores keys a newer release added and takes an enum value it doesn't list. `validate`, and `dumps` (which checks before it writes), reject both.
- The models are generated from the JSON Schemas (Apache-2.0) of an ArkWarden Import release, which are shipped in the package: `schema("report")` returns one.
- It needs no binary and holds no AGPL code. To run ArkWarden Import from Python, use [`arkwarden-import`](https://pypi.org/project/arkwarden-import/).

Licensed under the Apache License 2.0.
