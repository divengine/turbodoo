# SPDX-License-Identifier: GPL-3.0-or-later
"""OQL in the editor (docs/architecture/oql.md, step 3): a ``.oql`` window's colours, its problems underlined once
the keys stop, completion from its instance (the fake Odoo of tests/fake_odoo.py), and which instance it uses."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fake_odoo import KEY, FakeOdoo, inspector_for
from helpers import wait_for
from test_oql_service import seeded
from turbodoo.tui.app import TurbodooApp
from turbodoo.tui.oql import InstanceDialog, directive_instance

SIZE = (110, 32)


@pytest.fixture
def odoo():
    server = seeded(FakeOdoo())
    yield server
    server.close()


def workspace(tmp_path: Path, url: str, text: str, *, instances: int = 1) -> Path:
    inspector_for(tmp_path, url)  # writes ws/.turbodoo/settings.json with instance dev
    root = tmp_path / "ws"
    if instances > 1:
        settings = json.loads((root / ".turbodoo" / "settings.json").read_text())
        settings["instances"]["other"] = settings["instances"]["dev"]
        (root / ".turbodoo" / "settings.json").write_text(json.dumps(settings))
    (root / "query.oql").write_text(text)
    return root / "query.oql"


def oql_window(app):
    return next(w for w in app.editors() if w.path.suffix == ".oql")


def test_the_first_line_may_name_the_instance():
    assert directive_instance("-- turbodoo: instance=dev\nSELECT 1") == "dev"
    assert directive_instance("  --turbodoo:instance=acme.prod") == "acme.prod"
    assert directive_instance("SELECT 1\n-- turbodoo: instance=dev") is None


async def test_an_oql_file_is_coloured_and_its_problems_are_underlined(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url, "SELECT name FRM res.partner\n")
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: any(w.path == path for w in app.editors()), what="the .oql window")
        editor = oql_window(app).editor
        assert editor.language == "oql"
        await wait_for(pilot, lambda: bool(editor.diagnostics), what="the syntax problem")
        (problem,) = editor.diagnostics
        assert editor.text[problem.start:problem.end] == "FRM" and problem.message == "expected FROM, got 'FRM'"
        editor.replace("FROM", editor.document.get_location_from_index(12), editor.document.get_location_from_index(15))
        await wait_for(pilot, lambda: not editor.diagnostics, what="no problem once fixed")
        assert not [r for r in odoo.requests if r["path"].startswith("/json/2/")]  # typing reads nothing


async def test_ctrl_space_completes_models_and_fields_from_the_instance(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url, "SELECT country_id.co FROM res.partner WHERE nmae = 'x'\n")
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: any(w.path == path for w in app.editors()), what="the .oql window")
        window = oql_window(app)
        editor = window.editor
        editor.focus()
        editor.move_cursor((0, 20))  # after "country_id.co"
        await pilot.press("ctrl+space")
        await wait_for(pilot, lambda: editor.completing, what="the completion list")
        assert [item.label for item in editor._popup.result.items] == ["code"]
        await pilot.press("enter")
        assert editor.text.startswith("SELECT country_id.code FROM res.partner")
        # the fields are read now: the misspelt name is underlined too
        await wait_for(pilot, lambda: any("nmae" in d.message for d in editor.diagnostics), what="the name problem")
        editor.load_text("SELECT name FROM res.p")
        editor.move_cursor((0, 22))
        await pilot.press("ctrl+space")
        await wait_for(pilot, lambda: editor.completing, what="the models")
        assert [i.label for i in editor._popup.result.items][:1] == ["res.partner"]


async def test_with_two_instances_the_window_asks_which_one_once(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url, "SELECT na FROM res.partner\n", instances=2)
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: any(w.path == path for w in app.editors()), what="the .oql window")
        window = oql_window(app)
        assert app.oql_instance(window) is None
        window.editor.focus()
        window.editor.move_cursor((0, 9))
        await pilot.press("ctrl+space")
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), InstanceDialog),
                       what="the instance dialog")
        await pilot.press("down", "enter")
        await wait_for(pilot, lambda: window.editor.completing, what="the completion list")
        assert app.oql_instance(window) == "other"
        assert [i.label for i in window.editor._popup.result.items] == ["name", "display_name"]  # starts, then contains
