# Conformance cases

The cases the ArkWarden Import packages for other languages run, so that each reads and writes the documents of `arkwarden-import` the same way:

- `cases.json`: what each client must do with a fixture and what it must get back.
- `documents/`: valid documents of every kind `arkwarden-import` writes.
- `invalid.json`: documents a strict reader must refuse, and why.
- `fixtures/`: what the cases run against.

This directory is the canonical copy. [arkwarden-import-python](https://github.com/arkwarden-io/arkwarden-import-python) and [arkwarden-import-typescript](https://github.com/arkwarden-io/arkwarden-import-typescript) vendor it unchanged, and their CI fails when their copy differs from this one, so a change lands here first.

The files are Apache-2.0 (see `REUSE.toml`), like the schemas under `schemas/`, so the packages can carry them.

The `export-*` goldens are what `arkwarden-import export` writes for a fixture, and `internal/cli`'s `TestConformanceExportGoldens` fails when one differs. A fixture's report changes the `run_id`, which is a hash of it, so after editing one, rewrite the goldens of its cases (run each case's `args` against a copy of the fixture, with `{dir}` set to the copy, and keep the standard output) and review the diff.
