# Copyright 2026 Gabriel Ignat
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path

import pytest
from arkwarden_import.argv import build_argv
from arkwarden_import.binary import cloud_in
from arkwarden_import.options import CLOUDS, FLAGS


def test_options_become_flags_in_the_order_given():
    assert build_argv(
        "import aws", {"regions": ["eu-west-2", "us-east-1"], "out": "infra", "allow_partial": True, "list_parallel": 8}
    ) == [
        "import",
        "aws",
        "--regions=eu-west-2",
        "--regions=us-east-1",
        "--out=infra",
        "--allow-partial=true",
        "--list-parallel=8",
    ]


def test_a_bool_can_be_turned_off_for_a_flag_that_is_on_by_default():
    assert "--merge-environments=false" in build_argv("import aws", {"merge_environments": False})


def test_none_means_the_option_is_not_given():
    assert build_argv("import aws", {"out": None}) == ["import", "aws"]


def test_a_path_is_taken_for_a_string_flag():
    assert build_argv("verify", {"out": Path("a b") / "c"}) == ["verify", f"--out={Path('a b') / 'c'}"]


def test_a_slice_item_with_a_comma_is_quoted_as_the_flag_reads_it():
    assert build_argv("import aws", {"owner_keys": ["a,b", 'say "x"', "plain"]}) == [
        "import",
        "aws",
        '--owner-keys="a,b"',
        '--owner-keys="say ""x"""',
        "--owner-keys=plain",
    ]
    # an array flag is not split, so its items are not quoted
    assert build_argv("import aws", {"id": ["a,b"]}) == ["import", "aws", "--id=a,b"]


def test_the_match_with_dependencies_and_app_options_of_the_importer_are_flags():
    assert build_argv("import aws", {"match": "tag:app=web", "with_dependencies": True}) == [
        "import",
        "aws",
        "--match=tag:app=web",
        "--with-dependencies=true",
    ]
    assert build_argv("discover aws", {"app": ["web", "api"], "app_dependents": True}) == [
        "discover",
        "aws",
        "--app=web",
        "--app=api",
        "--app-dependents=true",
    ]


def test_a_misspelt_or_missing_option_is_a_type_error():
    with pytest.raises(TypeError, match="no option 'regionz'"):
        build_argv("import aws", {"regionz": ["x"]})
    with pytest.raises(TypeError, match="no option 'regions'"):
        build_argv("verify", {"regions": ["x"]})


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"allow_partial": "yes"}, "bool"),
        ({"list_parallel": "8"}, "int"),
        ({"list_parallel": True}, "int"),
        ({"regions": "eu-west-2"}, "list of strings"),
        ({"out": 3}, "string"),
        ({"rate_limit": "fast"}, "number"),
    ],
)
def test_an_option_of_the_wrong_type_is_a_type_error(options, message):
    with pytest.raises(TypeError, match=message):
        build_argv("import aws", options)


def test_an_unknown_command_is_a_value_error():
    with pytest.raises(ValueError, match="unknown command"):
        build_argv("frobnicate", {})


def test_the_flags_of_a_parent_reach_its_subcommands():
    # `discover` has the persistent --config and --pick; `discover aws` doesn't list them itself
    assert FLAGS["discover aws"]["pick"] == ("pick", "bool")
    assert FLAGS["import aws"]["config"] == ("config", "string")
    assert FLAGS["aws"]["out"] == ("out", "string")


def test_every_cloud_has_both_commands():
    assert CLOUDS == ("aws", "azure", "google")
    for cloud in CLOUDS:
        assert f"discover {cloud}" in FLAGS and f"import {cloud}" in FLAGS


@pytest.mark.parametrize(
    ("args", "cloud"),
    [
        (["discover", "aws"], "aws"),
        (["import", "google", "--check"], "google"),
        (["azure"], "azure"),
        (["verify"], None),
        (["--verbose", "aws"], None),
        ([], None),
    ],
)
def test_the_cloud_of_a_command_line(args, cloud):
    assert cloud_in(args) == cloud
