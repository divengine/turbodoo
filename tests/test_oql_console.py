# SPDX-License-Identifier: GPL-3.0-or-later
"""The OQL console (docs/architecture/oql.md, step 4) against the fake Odoo of tests/fake_odoo.py: a query and its
table, the confirmation of a change (Cancel by default, the count typed for a DELETE), the journal's Undo, Run > Run
in a ``.oql`` window, history, and the shell's code."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from fake_odoo import KEY, FakeOdoo, inspector_for
from helpers import wait_for
from test_oql_service import seeded
from turboframe.ui.contract import contract_problems

from turbodoo.core.livemodels import LiveField
from turbodoo.core.oql import compile_statement, parse
from turbodoo.services.oql import Journal
from turbodoo.tui.app import TurbodooApp
from turbodoo.i18n import _
from turbodoo.tui.oql_console import (CM_COPY_CSV, CM_COPY_PYTHON, CM_RELATED, ChangeDialog, JournalDialog,
                                     OqlConsoleWindow, python_code)

SIZE = (120, 40)


@pytest.fixture
def odoo():
    server = seeded(FakeOdoo())
    yield server
    server.close()


def workspace(tmp_path: Path, url: str, text: str = "", *, writes: bool = True) -> Path:
    inspector_for(tmp_path, url, writes=writes, trusted=True)  # ws/.turbodoo/settings.json: instance dev
    path = tmp_path / "ws" / "query.oql"
    path.write_text(text)
    return path


def dialog(app):
    return getattr(app.screen, "dialog", None)


async def started(pilot, app, path: Path) -> OqlConsoleWindow:
    await wait_for(pilot, lambda: any(w.path == path for w in app.editors()), what="the .oql window")
    console = app.oql_console("dev")
    await wait_for(pilot, lambda: console.is_mounted and app.focused is console.editor, what="the console")
    return console


async def run(pilot, console: OqlConsoleWindow, text: str) -> None:
    console.editor.load_text(text)
    console.editor.focus()
    await pilot.press("ctrl+f9")


def test_python_code_is_the_same_query_for_the_shell():
    def field(name, kind, relation=None):
        return LiveField(name, kind, relation=relation)

    def fields(model):
        return {"res.partner": {"name": field("name", "char"), "email": field("email", "char"),
                                "active": field("active", "boolean"),
                                "country_id": field("country_id", "many2one", "res.country")},
                "res.country": {"code": field("code", "char")}}[model]

    def plan(text):
        return compile_statement(parse(text)[0], fields)

    assert python_code(plan("SELECT name, country_id.code FROM res.partner WHERE country_id.code = 'SR' "
                            "ORDER BY name LIMIT 5")) == (
        "env['res.partner'].search_read([('country_id.code', '=', 'SR')], ['name', 'country_id'], "
        "order='name asc', limit=5)")
    assert python_code(plan("SELECT count(*) FROM res.partner")) == "env['res.partner'].search_count([])"
    assert python_code(plan("UPDATE res.partner SET active = FALSE WHERE id = 3")) == (
        "env['res.partner'].search([('id', '=', 3)]).write({'active': False})")
    assert python_code(plan("DELETE FROM res.partner WHERE id IN (3, 4)")) == (
        "env['res.partner'].search([('id', 'in', [3, 4])]).unlink()")


async def test_the_console_runs_a_query_into_its_table(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url)
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        console = await started(pilot, app, path)
        await run(pilot, console, "SELECT name, country_id FROM res.partner ORDER BY name")
        await wait_for(pilot, lambda: console.table is not None and len(console.table.records) == 4,
                       what="the rows")
        table = console.table
        assert [table.columns_def[0].text(r) for r in table.records] == ["Anna", "Bert", "Carla", "Dirk"]
        assert table.columns_def[1].text(table.records[2]) == "Netherlands"  # a many2one shows its name
        await wait_for(pilot, lambda: "4 of 4 rows" in str(console.status.render()), what="the status")
        assert "dev · api · database acme" in str(console.status.render())
        assert contract_problems(app) == []  # TurboFrame's interaction contract, with the console and its table
        table.sort_by(table.columns_def[0].name, descending=True)  # a click on the title: the server sorts
        await wait_for(pilot, lambda: table.columns_def[0].text(table.records[0]) == "Dirk", what="sorted")
        console.editor.focus()
        await pilot.press("tab")  # from the editor to the results
        await wait_for(pilot, lambda: app.focused is table, what="the table focused")
        await pilot.press("r", "l")  # typed over the table: a filter on the server
        await wait_for(pilot, lambda: len(table.records) == 1, what="the filter")
        assert table.columns_def[0].text(table.records[0]) == "Carla"
        await pilot.press("shift+tab")
        await wait_for(pilot, lambda: app.focused is console.editor, what="back in the editor")
        assert table.filter_line is not None and "Carla" not in str(table.filter_line.render())
        # the history: Up on an empty editor
        console.editor.load_text("")
        console.editor.focus()
        await pilot.press("up")
        assert console.editor.text == "SELECT name, country_id FROM res.partner ORDER BY name"
        await pilot.press("down")
        assert console.editor.text == ""


async def test_a_change_is_confirmed_on_its_own_and_cancel_is_the_default(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url)
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        console = await started(pilot, app, path)
        statement = "UPDATE res.partner SET email = 'x@new.example' WHERE country_id.code = 'SR'"
        await run(pilot, console, statement)
        await wait_for(pilot, lambda: isinstance(dialog(app), ChangeDialog) and dialog(app).cancel_selected,
                       what="the confirmation")
        await wait_for(pilot, lambda: app.focused is not None and app.focused.id == "cancel", what="Cancel focused")
        text = str(dialog(app).query_one(".dlg-text").render())
        assert "2 records of res.partner will change" in text and "anna@old.example -> x@new.example" in text
        await pilot.press("enter")  # the default: Cancel
        await wait_for(pilot, lambda: "Cancelled" in str(console.status.render()), what="cancelled")
        assert odoo.records["res.partner"][0]["email"] == "anna@old.example"
        assert not [r for r in odoo.requests if r["path"].endswith("/write")]

        await run(pilot, console, statement)
        await wait_for(pilot, lambda: isinstance(dialog(app), ChangeDialog) and dialog(app).cancel_selected,
                       what="the confirmation again")
        await pilot.click("#apply")
        await wait_for(pilot, lambda: "2 records of res.partner updated" in str(console.status.render()),
                       what="updated")
        assert [p["email"] for p in odoo.records["res.partner"][:2]] == ["x@new.example"] * 2
        assert len(Journal.default().entries()) == 1

        # the journal's Undo: written into a new window, never run
        app.run_command(app_command("CM_OQL_JOURNAL"))
        await wait_for(pilot, lambda: isinstance(dialog(app), JournalDialog), what="the journal")
        await pilot.press("enter")
        folder = Journal.default().folder
        await wait_for(pilot, lambda: any(w.path is not None and w.path.parent == folder for w in app.editors()),
                       what="the Undo window")
        undo = next(w for w in app.editors() if w.path is not None and w.path.parent == folder)
        assert undo.editor.language == "oql" and undo.path.suffix == ".oql"  # beside the journal, never in ws
        assert oct(undo.path.stat().st_mode & 0o777) == "0o600" or sys.platform == "win32"
        assert "UPDATE res.partner SET email = 'anna@old.example' WHERE id IN (10);" in undo.editor.text
        assert undo.editor.text.startswith("-- turbodoo: instance=dev\n")
        assert len([r for r in odoo.requests if r["path"].endswith("/write")]) == 1


async def test_a_delete_asks_for_the_number_of_records(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url)
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        console = await started(pilot, app, path)
        await run(pilot, console, "DELETE FROM res.partner WHERE active = FALSE OR email IS NULL")
        await wait_for(pilot, lambda: isinstance(dialog(app), ChangeDialog) and dialog(app).cancel_selected,
                       what="the confirmation")
        box = dialog(app)
        assert "cannot be undone" in str(box.query_one(".dlg-text").render())
        await pilot.click("#apply")  # without the count: refused
        await pilot.pause()
        assert dialog(app) is box and len(odoo.records["res.partner"]) == 4
        box.typed.data = "2"
        await pilot.click("#apply")
        await wait_for(pilot, lambda: "2 records of res.partner deleted" in str(console.status.render()),
                       what="deleted")
        assert [p["id"] for p in odoo.records["res.partner"]] == [10, 12]


async def test_run_in_an_oql_window_shows_the_results_in_its_instance_console(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url, "SELECT name FROM res.country;\nSELECT code FROM res.country WHERE "
                                         "code = 'SR'\n", writes=False)
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: any(w.path == path for w in app.editors()), what="the .oql window")
        window = next(w for w in app.editors() if w.path == path)
        window.editor.focus()
        window.editor.move_cursor((1, 3))  # in the second statement
        await pilot.press("ctrl+f9")
        await wait_for(pilot, lambda: bool(app.oql_consoles()) and app.oql_consoles()[0].table is not None
                       and len(app.oql_consoles()[0].table.records) == 1, what="the console's rows")
        console = app.oql_consoles()[0]
        assert console.instance == "dev"
        await wait_for(pilot, lambda: app.focused is window.editor, what="the keyboard back in the file")
        assert console.table.columns_def[0].text(console.table.records[0]) == "SR"
        # a change on a route without "writes": refused before any preview
        window.editor.load_text("UPDATE res.country SET code = 'XX' WHERE id = 1")
        window.editor.move_cursor((0, 2))
        await pilot.press("ctrl+f9")
        await wait_for(pilot, lambda: "read_only" in str(console.status.render()), what="refused")
        assert not isinstance(dialog(app), ChangeDialog)


async def test_the_tables_actions(tmp_path, odoo, monkeypatch):
    monkeypatch.setenv("ODOO_KEY", KEY)
    path = workspace(tmp_path, odoo.url)
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        console = await started(pilot, app, path)
        await run(pilot, console, "SELECT name, country_id FROM res.partner WHERE country_id.code = 'SR'")
        await wait_for(pilot, lambda: console.table is not None and len(console.table.records) == 2, what="rows")
        assert (_("Query {column}").format(column="country_id"), CM_RELATED + 1) in console.table.actions
        app.oql_action(console, CM_COPY_PYTHON, [])
        await wait_for(pilot, lambda: app.clipboard.startswith("env['res.partner'].search_read("), what="Python")
        app.oql_action(console, CM_COPY_CSV, [])
        await wait_for(pilot, lambda: app.clipboard == "name\tcountry_id\nAnna\tSuriname\nBert\tSuriname\n",
                       what="CSV")
        app.oql_action(console, CM_RELATED + 1, [console.table.records[0]])  # the record its many2one names
        await wait_for(pilot, lambda: console.editor.text == "SELECT * FROM res.country WHERE id = 1", what="query")
        await wait_for(pilot, lambda: console.table.source.plan.model == "res.country"
                       and len(console.table.records) == 1, what="the country")


def app_command(name: str) -> int:
    from turbodoo.tui import oql_console
    return getattr(oql_console, name)
