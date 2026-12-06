# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
"""The document `arkwarden-import version --format json` prints.

It is the contract between a binary and a program that drives it: see
docs/reference/stability.md in ArkWarden Import. It has no JSON Schema file, so
this model is written by hand.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class EngineRange(BaseModel):
    """The oldest release of an engine the generated configuration works with,
    and the newest release it is tested with."""

    model_config = ConfigDict(extra="ignore")

    minimum: str
    tested: str


class EngineSupport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    terraform: EngineRange
    opentofu: EngineRange


class VersionInfo(BaseModel):
    """What a binary says about itself."""

    model_config = ConfigDict(extra="ignore")

    version: str
    """The release, as `arkwarden-import version` prints it (`v0.1.0`)."""
    cloud: list[str]
    """The clouds this binary has, by the name of their command; one for a release build."""
    engine_support: EngineSupport
    contract: int
    """The version of the contract: the commands and flags, the exit codes, the JSON documents."""
    commit: str
    """The commit the binary was built from, or `unknown`."""
