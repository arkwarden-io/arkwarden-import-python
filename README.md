<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/arkwarden-io/.github/main/brand/logo-white.svg">
  <img alt="ArkWarden" src="https://raw.githubusercontent.com/arkwarden-io/.github/main/brand/logo-black.svg" width="240">
</picture>

# ArkWarden Import for Python

Published on PyPI since version 0.1.2. Install the client with the binary for your cloud, or run it without installing:

```sh
pip install "arkwarden-import[aws]"      # or [azure], [google]
pipx run "arkwarden-import[aws]" discover aws
```

[ArkWarden Import](https://github.com/arkwarden-io/arkwarden-import) as Python packages on PyPI: the signed release binary in wheels, and a typed client that runs it and reads what it writes. This repository has no product logic. It builds the packages from a release, and generates the types from that release's JSON Schemas and command contract. The npm packages are built in [arkwarden-import-typescript](https://github.com/arkwarden-io/arkwarden-import-typescript).

| Layer | PyPI | Licence |
|---|---|---|
| Binary, one for each cloud (`aws`, `azure`, `google`) and platform | `arkwarden-import-<cloud>` | AGPL-3.0-only (the binary, unchanged) |
| Typed client | `arkwarden-import` | Apache-2.0 |
| Document types and validators | `arkwarden-import-types` | Apache-2.0 |

```sh
pipx run "arkwarden-import[aws]" discover aws       # runs the binary
pip install arkwarden-import-types                   # only the types: no binary, no AGPL code
```

The client starts the binary as a child process and reads files and stdout, so importing it does not put the AGPL on the importer's program. See [python/client](python/client/README.md) and [python/types](python/types/README.md).

## How it fits together

- `upstream/` holds the JSON Schemas and the command contract (`contract.json`) of one ArkWarden Import release, copied by `scripts/sync_upstream.py`. Everything generated is made from it.
- `scripts/generate.py` writes the Python models (pydantic v2, `datamodel-code-generator`), the schemas shipped in the types package, and the option types and argument tables of the client. Generated files are committed; CI regenerates and fails on any difference.
- `scripts/fetch_release.py` downloads a release's archives and checks the cosign signature of the checksum file, every archive against it, and each archive's build provenance. `scripts/build_wheels.py` repackages them. Nothing is compiled, and the binary in a wheel is the one in the archive, byte for byte. `scripts/smoke.py` installs the result in a clean environment and runs it.
- Versions follow the ArkWarden Import release (`v0.1.0` is `0.1.0`, `v0.1.0-rc.1` is `0.1.0rc1`). `scripts/set_version.py` puts one in every package.

## Vendored files

Three sets of files are copies, byte for byte, of files in [arkwarden-import](https://github.com/arkwarden-io/arkwarden-import), the same ones [arkwarden-import-typescript](https://github.com/arkwarden-io/arkwarden-import-typescript) vendors:

| Here | In arkwarden-import (main) |
|---|---|
| `upstream/schemas/*.schema.json` | `schemas/*.schema.json` |
| `upstream/contract.json` | `internal/cli/testdata/cli_contract.golden.json` |
| `conformance/` (the cases, the documents and the fixtures) | `conformance/` |

A change to a schema, to the contract or to a conformance case lands in arkwarden-import first, where its Go tests produce the cases, and is then copied here unchanged (`scripts/sync_upstream.py` for the schemas and the contract). Never edit these files here. `scripts/check-vendored` compares them with arkwarden-import (its `main` unless `--ref` says otherwise) and fails on any difference. CI runs it against the revision `upstream/UPSTREAM.json` records, and the release workflow against the tag it packages; a second CI job only reports whether `main` has moved on. Until `conformance/` exists in arkwarden-import, the check reports that and compares the schemas and the contract only. `--ref` and `--checkout PATH` compare with another revision or a local clone instead.

## Working on it

```sh
python -m venv .venv && . .venv/bin/activate && pip install --require-hashes -r requirements-dev.txt && pip install --no-deps --no-build-isolation -e python/types -e python/client

python scripts/sync_upstream.py --checkout ../arkwarden-import   # or --release v0.1.0
python scripts/generate.py
python scripts/check-vendored

(cd python/types && pytest) && (cd python/client && pytest) && pytest tests
ARKWARDEN_IMPORT_BINARY=/path/to/arkwarden-import ...             # also runs the conformance cases
```

Python 3.11 or later. The packaging tests build a test release (`scripts/make_test_release.py`) whose binary is a small stand-in script. The release workflow is `workflow_dispatch` only: it takes a release tag of ArkWarden Import and publishes through PyPI trusted publishing (environment `pypi`); with `dry_run`, the default, it builds, checks and smoke-tests everything and publishes nothing.

## Licence

Apache-2.0 for everything in this repository (see [LICENSE](LICENSE)); the binary packages the scripts build are AGPL-3.0-only, with the MPL-2.0 and Apache-2.0 texts of the release, as [NOTICE](NOTICE) says. Contributions need the [CLA](CLA.md).
