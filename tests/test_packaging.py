# SPDX-License-Identifier: GPL-3.0-or-later
"""The package as installed: its metadata, its console script, and the release note of its version."""

from __future__ import annotations

import tomllib
from importlib import metadata

from helpers import ROOT

import turbodoo


def test_installed_metadata():
    meta = metadata.metadata("turbodoo")
    assert meta["Name"] == "turbodoo"
    assert meta["Version"] == turbodoo.__version__
    assert meta["Requires-Python"] == ">=3.11"
    assert meta["License-Expression"] == "GPL-3.0-or-later"


def test_console_script():
    [script] = [ep for ep in metadata.entry_points(group="console_scripts") if ep.name == "turbodoo"]
    assert script.value == "turbodoo.cli.main:entry_point"


def test_textual_vision_is_pinned_exactly():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    assert "textual-vision==0.0.1" in deps
    assert not any(d.startswith("divide") for d in deps), "Turbodoo never depends on Divide"


def test_the_version_has_its_release_note():
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert (ROOT / "releases" / f"{version}.md").is_file()
