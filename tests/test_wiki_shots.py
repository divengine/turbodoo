# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/wiki_shots.py refuses a picture that shows something of the machine's or of the user's."""

from __future__ import annotations

import getpass
import importlib.util
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"


@pytest.fixture
def shots(monkeypatch):
    spec = importlib.util.spec_from_file_location("wiki_shots", TOOLS / "wiki_shots.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "GIT_IDENTITY", ["Jane Example", "jane@example.org"])
    return module


def svg(text: str) -> str:
    """As Textual exports a screen: spans, and no-break spaces as entities."""
    return '<svg><text><tspan class="r1">' + text.replace(" ", "&#160;") + "</tspan></text></svg>"


def test_a_demo_path_passes(shots):
    shots.check_private(svg("python · /var/tmp/turbodoo-shots-ab12/demo/git/odoo-addons/library/models/book.py"), "x")
    shots.check_private(svg("Configuration file (optional: -c; passwords go there or in ~/.pgpass)"), "x")


@pytest.mark.parametrize("shown", [
    str(Path.home()) + "/src/addons/book.py",
    "python · ~/workspace/odoo-community/odoo/orm/models.py",
    "Author  Jane Example <jane@example.org>",
    "Author  JANE@EXAMPLE.ORG",
])
def test_a_private_path_or_identity_stops_the_run(shots, shown):
    with pytest.raises(SystemExit, match="not saved"):
        shots.check_private(svg(shown), "x")


def test_the_users_name_stops_the_run(shots):
    with pytest.raises(SystemExit, match="not saved"):
        shots.check_private(svg(f"Commit by {getpass.getuser()}"), "x")


def test_the_demo_is_made_where_no_session_path_shows(shots, monkeypatch):
    monkeypatch.delenv("TURBODOO_SHOTS_TMP", raising=False)
    monkeypatch.setenv("TMPDIR", str(Path.home() / "session-tmp"))
    root = shots.work_root()
    assert root is None or not root.startswith(str(Path.home()))
    monkeypatch.setenv("TURBODOO_SHOTS_TMP", "/var/tmp")
    assert shots.work_root() == "/var/tmp"
