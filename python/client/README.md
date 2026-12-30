# arkwarden-import

A typed Python client for [ArkWarden Import](https://github.com/arkwarden-io/arkwarden-import), which turns existing cloud resources into Terraform or OpenTofu configuration that plans with no changes.

```sh
pip install "arkwarden-import[aws]"      # or [azure], [google]
pipx run "arkwarden-import[aws]" discover aws
```

`arkwarden-import[aws]` installs the client and the `arkwarden-import-aws` package, which holds the binary of the release. The `arkwarden-import` command that comes with it runs that binary in place, so a signal, an exit code or the terminal is the binary's own.

```python
from arkwarden_import import Client, Outcome

client = Client("aws", on_stderr=print)
result = client.import_(regions=["eu-west-2"], out="infrastructure", allow_partial=True)

print(result.outcome)  # Outcome.PARTIAL
print(result.report.totals.imported)  # a typed model of _reports/report.json
if result.outcome is Outcome.OK:
    drift = client.drift(out="infrastructure", detailed_exitcode=True)
    print(drift.outcome, drift.drift)  # Outcome.DRIFT when there is drift
```

- **Typed options.** `Client("aws")` is checked against the command contract of the release: a misspelt option is a type error in your editor and a `TypeError` at run time. Every flag of `discover`, `import`, `drift`, `verify`, `report` and `export` is an option (`allow_partial=True` is `--allow-partial=true`); `client.command("cfn convert", ...)` runs any other command.
- **Results, not exceptions.** An import that left something out, drift that is left, a failed check: each is a result with an `Outcome` (`OK`, `INCOMPLETE`, `PARTIAL`, `DRIFT`, `REJECTED`, `INTERRUPTED`) and the document it wrote, typed. Only a command that could not run (exit 2) raises `CouldNotRun`, with what it said. `drift` and `verify` also exit 2 when some root could not be checked, and still write the document for the others: it is `CouldNotRun.document` (`None` when stdout had none).
- **Documents.** `result.report`, `result.drift`, `result.roots` (verify), `result.selection` (discover) and `result.document` (export) are the models of [`arkwarden-import-types`](https://pypi.org/project/arkwarden-import-types/), lenient to read: a key a newer release added is ignored.
- **Only this run's files.** `result.report` and `result.selection` are what this run printed or wrote. A file an earlier run left, or one committed to the repository, is not returned. With `check=True` or `print_accounts=True` they are `None`.
- **The contract.** Before the first command the client asks the binary for `version --format json` and refuses one whose `contract` it does not know (`UnsupportedContract`).
- **asyncio.** `AsyncClient("aws")` has the same methods as coroutines; cancelling one stops the binary.
- **Stopping.** The binary gets its own stdin (never yours) and `ARKWARDEN_IMPORT_STOP_ON_STDIN_CLOSE=true`. On `timeout=` or cancel the client closes that stdin, which the binary takes as Ctrl-C (it stops and writes its report), and gives it ten seconds; then it sends SIGTERM and, ten seconds later, SIGKILL to the binary's process group, which holds the processes it started (on Windows it ends the binary and the Terraform it started with `taskkill`). The binary runs in a session of its own, so Ctrl-C in a terminal reaches it through the client, not directly. An older binary ignores the variable and is signalled after those ten seconds.
- **Where the binary comes from.** `Client(binary=...)`, then `ARKWARDEN_IMPORT_BINARY`, then the installed package of the cloud, then `arkwarden-import` on `PATH` (never the command this package installs). A relative path in `binary=` or the variable is relative to the directory the client was created in, not to `cwd=`. A bare program name there is looked up in the absolute directories of `PATH`, never in the working directory. Cloud credentials come from the usual chain of the environment the binary runs in; `env=` adds variables.

The client downloads nothing and sends nothing anywhere. It needs Terraform or OpenTofu only as the binary does (see the ArkWarden Import docs).

Licensed under the Apache License 2.0. The binary packages it installs are AGPL-3.0-only.
