# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""A typed client for ArkWarden Import.

    from arkwarden_import import Client

    client = Client("aws")
    result = client.import_(regions=["eu-west-2"], out="infrastructure", allow_partial=True)
    print(result.outcome, result.report.totals.imported)

It runs the `arkwarden-import` binary as a child process (the one in the
`arkwarden-import-aws` package, `-azure` or `-google`, or one on PATH), builds
its arguments from typed options, maps the exit code to an `Outcome` and returns
the documents it writes as typed models. Only a command that could not run raises.
"""

from arkwarden_import_types import VersionInfo

from .binary import BINARY_ENV, find_binary
from .client import SUPPORTED_CONTRACTS, AsyncBaseClient, BaseClient, ClientConfig
from .clients import (
    AsyncAwsClient,
    AsyncAzureClient,
    AsyncClient,
    AsyncGoogleClient,
    AwsClient,
    AzureClient,
    Client,
    GoogleClient,
)
from .errors import (
    ArkWardenImportError,
    BinaryNotFound,
    CommandFailed,
    CouldNotRun,
    InvalidOutput,
    UnexpectedExit,
    UnsupportedContract,
)
from .results import (
    DiscoverResult,
    DriftResult,
    ExportResult,
    ImportResult,
    Outcome,
    ReportResult,
    Result,
    VerifyResult,
)

__version__ = "0.1.0"

__all__ = [
    "BINARY_ENV",
    "SUPPORTED_CONTRACTS",
    "ArkWardenImportError",
    "AsyncAwsClient",
    "AsyncAzureClient",
    "AsyncBaseClient",
    "AsyncClient",
    "AsyncGoogleClient",
    "AwsClient",
    "AzureClient",
    "BaseClient",
    "BinaryNotFound",
    "Client",
    "ClientConfig",
    "CommandFailed",
    "CouldNotRun",
    "DiscoverResult",
    "DriftResult",
    "ExportResult",
    "GoogleClient",
    "ImportResult",
    "InvalidOutput",
    "Outcome",
    "ReportResult",
    "Result",
    "UnexpectedExit",
    "UnsupportedContract",
    "VerifyResult",
    "VersionInfo",
    "__version__",
    "find_binary",
]
