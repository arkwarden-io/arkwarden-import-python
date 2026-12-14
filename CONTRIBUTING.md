# Contributing

Thank you for helping. This repository builds the ArkWarden Import Python packages from an ArkWarden Import release and generates the types from its JSON Schemas and command contract. It has no product logic: a change to a schema, to the contract or to a conformance case belongs in [arkwarden-import](https://github.com/arkwarden-io/arkwarden-import) first (see "Vendored files" in the [README](README.md)).

## Workflow

- Branch from `main` and open the pull request against it. Keep it to one logical change.
- Pull requests are squash-merged, so the title becomes the commit on `main`: write it as a [Conventional Commit](https://www.conventionalcommits.org/), such as `fix(client): read the report when the binary exits 3`.
- A pull request merges once its checks are green, the CLA check included.

## Contributor License Agreement

Contributions are accepted under the [Contributor License Agreement](CLA.md). On your first pull request the `cla` workflow asks you to comment

> I have read the CLA Document and I hereby sign the CLA

once; it covers all your later pull requests.

## Checking a change

Python 3.11 or later. The commands are in the README's "Working on it". In short:

```sh
python -m venv .venv && . .venv/bin/activate && pip install --require-hashes -r requirements-dev.txt && pip install --no-deps --no-build-isolation -e python/types -e python/client
python scripts/generate.py                  # generated files are committed; CI fails on a difference
python scripts/check-vendored
(cd python/types && pytest) && (cd python/client && pytest) && pytest tests
```

The `version` in the `pyproject.toml` files on `main` is a placeholder (`0.1.0`, and the client pins the types at that version), not the version last published: the release workflow runs `scripts/set_version.py` and stamps the version of the Import release it packages. To install a checkout at a published version, run `python scripts/set_version.py v0.1.2` (the tag you want) first, and don't commit the result.

Never edit the vendored files (`upstream/`, `conformance/`) by hand.

## Licence

Everything here is Apache-2.0 (see [LICENSE](LICENSE)), covered by `REUSE.toml` or a header of its own. By contributing you agree your contribution is licensed that way, and the [CLA](CLA.md) you sign also grants the project owner the right to relicense it.
