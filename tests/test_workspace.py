# SPDX-License-Identifier: GPL-3.0-or-later
"""Workspace and global settings: schema, paths, precedence, trust, and the example workspaces of the design.

The examples in docs/architecture/examples/ are read here, by the test; the
core itself never reads a file.
"""

from __future__ import annotations

import json
from pathlib import PurePosixPath, PureWindowsPath

import pytest

from helpers import ROOT
from turbodoo.core.instances import RouteKind
from turbodoo.core.problems import ErrorCode
from turbodoo.core.workspace import (
    SCHEMA,
    Settings,
    SettingsScope,
    SourceRoot,
    open_workspace,
    parse_settings,
    settings_path,
)

EXAMPLES = ROOT / "docs" / "architecture" / "examples"
W, G = SettingsScope.WORKSPACE, SettingsScope.GLOBAL


def load(relative: str, scope: SettingsScope = W) -> Settings:
    outcome = parse_settings(json.loads((EXAMPLES / relative).read_text(encoding="utf-8")), scope)
    assert outcome.ok, [p.message for p in outcome.problems]
    return outcome.value


def problems(data: object, scope: SettingsScope = W) -> str:
    outcome = parse_settings(data, scope)
    assert not outcome.ok and all(p.code is ErrorCode.INVALID_SETTINGS for p in outcome.problems)
    return " | ".join(p.message for p in outcome.problems)


# ---------------------------------------------------------------- the example workspaces
def test_every_example_is_valid_and_holds_no_secret():
    for path in EXAMPLES.rglob("*.json"):
        text = path.read_text(encoding="utf-8")
        for word in ("api_key", "password", "token", "secret"):
            assert word not in text, (path, word)
    assert load("local-addons/.turbodoo/settings.json").instances == {}
    assert set(load("docker-compose/.turbodoo/settings.json").instances) == {"dev"}
    assert set(load("commander/global-settings.json", G).instances) == {"production"}


def test_the_settings_file_lives_in_the_workspace_folder():
    assert settings_path(PurePosixPath("/home/dev/acme")) == PurePosixPath("/home/dev/acme/.turbodoo/settings.json")


# ---------------------------------------------------------------- schema
def test_the_schema_version_is_required():
    assert "schema version" in problems({})


def test_a_newer_schema_is_refused_without_judging_the_rest():
    found = problems({"schema": SCHEMA + 1, "anything": {"new": True}})
    assert "newer Turbodoo" in found and "unknown settings" not in found


@pytest.mark.parametrize("schema", [0, "1", True, 1.0])
def test_a_schema_is_a_whole_number(schema):
    assert "whole number" in problems({"schema": schema})


def test_unknown_settings_are_errors_not_ignored():
    assert "unknown settings: instancse" in problems({"schema": 1, "instancse": {}})
    assert "unknown preference: colour" in problems({"schema": 1, "preferences": {"colour": "blue"}})


# ---------------------------------------------------------------- paths
def test_relative_sources_move_with_the_workspace():
    settings = load("local-addons/.turbodoo/settings.json")
    web = settings.sources["oca-web"]
    assert web.portable
    assert web.resolve(PurePosixPath("/home/dev/acme")) == PurePosixPath("/home/dev/acme/vendor/oca/web")
    assert web.resolve(PurePosixPath("/mnt/usb/acme")) == PurePosixPath("/mnt/usb/acme/vendor/oca/web")
    assert web.resolve(PureWindowsPath("C:/work/acme")) == PureWindowsPath("C:/work/acme/vendor/oca/web")


def test_paths_are_normalised_and_absolute_ones_are_not_portable():
    settings = parse_settings({"schema": 1, "sources": {
        "a": {"path": "./addons/"}, "b": {"path": "../shared/addons"}, "c": {"path": "/opt/odoo/addons"},
        "d": {"path": "C:/odoo/addons"}}}, W).value
    assert [s.path for s in settings.sources.values()] == ["addons", "../shared/addons", "/opt/odoo/addons",
                                                            "C:/odoo/addons"]
    assert [s.portable for s in settings.sources.values()] == [True, True, False, False]
    assert SourceRoot("c", "/opt/odoo/addons").resolve(PurePosixPath("/w")) == PurePosixPath("/opt/odoo/addons")


@pytest.mark.parametrize("path, words", [("addons\\custom", "with '/'"), ("~/addons", "'~' is not expanded"),
                                         ("", "non-empty")])
def test_paths_that_would_not_travel(path, words):
    assert words in problems({"schema": 1, "sources": {"a": {"path": path}}})


# ---------------------------------------------------------------- scopes
def test_trust_is_never_decided_by_the_workspace_itself():
    assert "decided in your global settings" in problems({"schema": 1, "trusted_workspaces": ["/x"]})


def test_sources_belong_to_a_workspace():
    assert "belong to a workspace" in problems({"schema": 1, "sources": {"a": {"path": "addons"}}}, G)


def test_an_instance_names_existing_sources():
    found = problems({"schema": 1, "instances": {"dev": {"sources": ["custom"]}}})
    assert "no source root named custom" in found


def test_a_secret_at_the_top_is_refused():
    found = problems({"schema": 1, "preferences": {"token": "s3cr3t"}})
    assert "secrets never go in settings" in found and "s3cr3t" not in found


# ---------------------------------------------------------------- one run: precedence and trust
def test_preferences_defaults_global_workspace_then_the_command():
    user = load("commander/global-settings.json", G)
    workspace = load("docker-compose/.turbodoo/settings.json")
    root = PurePosixPath("/home/dev/acme-dev")
    assert open_workspace(None, None).value.preferences == {"language": "en"}
    assert open_workspace(root, workspace, user).value.preferences == {"language": "es", "default_instance": "dev"}
    assert open_workspace(root, workspace, user, {"language": "fr"}).value.preferences["language"] == "fr"


def test_instances_come_from_both_scopes_and_say_where():
    user = load("commander/global-settings.json", G)
    workspace = load("commander/.turbodoo/settings.json")
    opened = open_workspace(PurePosixPath("/home/dev/work/acme-upgrade"), workspace, user).value
    assert opened.defined_in == {"production": G, "staging": W}
    assert opened.trusted  # the user's global settings list this folder


def test_the_same_name_in_both_scopes_is_an_error_never_a_merge():
    user = parse_settings({"schema": 1, "instances": {"staging": {"label": "mine"}}}, G).value
    workspace = load("commander/.turbodoo/settings.json")
    outcome = open_workspace(PurePosixPath("/w"), workspace, user)
    assert not outcome.ok and "defined in both" in outcome.problems[0].message


def test_a_workspace_nobody_trusted_is_not_trusted():
    workspace = load("docker-compose/.turbodoo/settings.json")
    assert not open_workspace(PurePosixPath("/home/dev/acme-dev"), workspace).value.trusted
    user = load("commander/global-settings.json", G)
    assert not open_workspace(PurePosixPath("/home/dev/acme-dev"), workspace, user).value.trusted


def test_no_workspace_global_instances_only():
    opened = open_workspace(None, None, load("commander/global-settings.json", G)).value
    assert opened.root is None and opened.sources == {} and set(opened.instances) == {"production"}
    assert opened.instances["production"].routes[0].kind is RouteKind.JSON2


def test_default_instance_must_exist():
    workspace = parse_settings({"schema": 1, "preferences": {"default_instance": "nope"}}, W).value
    outcome = open_workspace(PurePosixPath("/w"), workspace)
    assert "names no instance" in outcome.problems[0].message
