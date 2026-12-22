# SPDX-License-Identifier: GPL-3.0-or-later
"""The Odoo shell's assistant in the application (docs/architecture/shell-assistant.md): Ctrl+] then Ctrl+Space
on a shell window opens the picker on the folder's models, Enter walks a relation, and what is chosen lands at
the prompt without a line break: the fake odoo-bin sees it only once Enter is pressed in the shell."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import dialog_ready, screen_text, wait_for
from test_addons import write
from test_odoo_shell import _checkout
from turbodoo.services import debug as dbg

LIBRARY = '''from odoo import fields, models


class Book(models.Model):
    _name = "library.book"
    _description = "Book"

    name = fields.Char("Title")
    author_id = fields.Many2one("library.author", string="Author")
    state = fields.Selection([("draft", "Draft"), ("lent", "Lent")], string="Status")


class Author(models.Model):
    _name = "library.author"
    _description = "Author"

    book_ids = fields.One2many("library.book", "author_id")
'''


async def _type(pilot, text: str) -> None:
    for char in text:
        await pilot.press(char)


@pytest.mark.timeout(120)
async def test_ctrl_space_on_a_shell_writes_a_path_and_a_value_at_the_prompt(tmp_path: Path, monkeypatch):
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.debug import OdooDialog
    from turbodoo.tui.odoo_shell import CM_ODOO_SHELL
    from turbodoo.tui.shell_assist import AssistDialog

    setup = _checkout(tmp_path)
    folder = write(tmp_path / "custom", {
        "library/__manifest__.py": "{'name': 'Library', 'depends': ['base']}\n",
        "library/__init__.py": "from . import models\n",
        "library/models/__init__.py": "from . import book\n",
        "library/models/book.py": LIBRARY,
    })
    monkeypatch.setattr(dbg, "database_server",
                        lambda target, *a, **k: dbg.DatabaseServer("odoo.conf", "localhost", None, "test", "local"))
    app = TurbodooApp(folder, python=setup)
    async with app.run_test(size=(140, 40)) as pilot:
        await wait_for(pilot, lambda: app.folder is not None, what="the folder")
        app.run_command(CM_ODOO_SHELL)
        await wait_for(pilot, lambda: dialog_ready(app) and isinstance(app.screen.dialog, OdooDialog), what="dialog")
        app.screen.dialog.database.data = "dev_19"
        await pilot.press("enter")
        await wait_for(pilot, lambda: "Open an Odoo shell" in screen_text(app), what="the confirmation")
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.shell_windows(), what="the shell's window")
        window = app.shell_windows()[0]
        await wait_for(pilot, lambda: window.running and app.focused is window.view, what="the shell running")
        await wait_for(pilot, lambda: "ARGS shell" in screen_text(app), what="the shell's first line")
        assert "Ctrl+Space models and fields" in screen_text(app)  # the status line says how

        # Ctrl+Space with the keyboard in the shell is the shell's key: no picker
        await pilot.press("ctrl+space")
        await pilot.pause(0.2)
        assert not dialog_ready(app)

        def picker() -> AssistDialog | None:
            dialog = getattr(app.screen, "dialog", None)
            return dialog if isinstance(dialog, AssistDialog) and dialog.is_mounted else None

        # Ctrl+] then Ctrl+Space: the folder's models; Enter on a relation goes into its comodel
        await pilot.press("ctrl+right_square_bracket", "ctrl+space")
        await wait_for(pilot, lambda: picker() is not None and picker().models, what="the picker's models")
        dialog = picker()
        assert dialog.sources == ["folder"] and "folder custom (source)" in screen_text(app)
        assert [m.name for m in dialog.models] == ["library.author", "library.book"]
        await _type(pilot, "book")
        await pilot.press("enter")
        await wait_for(pilot, lambda: dialog.fields, what="library.book's fields")
        await _type(pilot, "author")
        await pilot.press("enter")
        await wait_for(pilot, lambda: dialog.steps == [("author_id", "library.author")] and dialog.fields,
                       what="library.author's fields")
        assert "library.book > author_id → library.author" in screen_text(app)
        await _type(pilot, "display_name")
        await pilot.press("enter")  # not a relation: the default button, Path
        await wait_for(pilot, lambda: picker() is None, what="the picker closed")
        await wait_for(pilot, lambda: app.focused is window.view and not window.view.released,
                       what="the keyboard back in the shell")
        await pilot.pause(0.3)
        assert "GOT author_id.display_name" not in screen_text(app)  # written, not run
        await pilot.press("enter")
        await wait_for(pilot, lambda: "GOT author_id.display_name" in screen_text(app), what="the line sent")

        # a selection's values: Enter lists them, Enter on one writes it quoted; Backspace went back a step
        await pilot.press("ctrl+right_square_bracket", "ctrl+space")
        await wait_for(pilot, lambda: picker() is not None and picker().models, what="the picker again")
        dialog = picker()
        await _type(pilot, "book")
        await pilot.press("enter")
        await wait_for(pilot, lambda: dialog.fields, what="library.book's fields")
        await _type(pilot, "author")
        await pilot.press("enter")
        await wait_for(pilot, lambda: dialog.steps and dialog.fields, what="into library.author")
        await pilot.press("backspace")  # the filter is empty: back to library.book
        await wait_for(pilot, lambda: not dialog.steps and any(f.name == "state" for f in dialog.fields),
                       what="back to library.book")
        await _type(pilot, "state")
        await pilot.press("enter")
        await wait_for(pilot, lambda: dialog.values_of is not None, what="the values")
        await pilot.press("down", "enter")
        await wait_for(pilot, lambda: picker() is None, what="the picker closed")
        await wait_for(pilot, lambda: app.focused is window.view and not window.view.released,
                       what="the keyboard back in the shell")
        await pilot.press("enter")
        await wait_for(pilot, lambda: "GOT 'lent'" in screen_text(app), what="the value sent")

        session = window.view.session
        await app.close_window(window, ask=False)
        await wait_for(pilot, lambda: session is None or session.closed, what="the program ended")


async def test_insert_model_or_field_without_a_shell_says_how(tmp_path: Path):
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.shell_assist import CM_INSERT_NAME

    app = TurbodooApp(tmp_path)
    async with app.run_test(size=(120, 36)) as pilot:
        await wait_for(pilot, lambda: app.folder is not None, what="the folder")
        app.run_command(CM_INSERT_NAME)
        await wait_for(pilot, lambda: "written into an Odoo shell" in screen_text(app), what="the message")


async def test_an_instance_shell_reads_its_instance_first_and_the_folder_second(tmp_path: Path):
    from fake_odoo import FakeOdoo, inspector_for
    from turbodoo.tui.shell_assist import FOLDER, INSTANCE, ShellCatalog

    server = FakeOdoo()
    try:
        inspector = inspector_for(tmp_path, server.url)

        class App:
            def inspector(self):
                return inspector

        catalog = ShellCatalog(App(), tmp_path / "ws", "dev")
        assert catalog.sources() == [INSTANCE, FOLDER]
        assert ShellCatalog(App(), None, "elsewhere").sources() == []  # no JSON-2 route, no folder: nothing
        models = await catalog.models(INSTANCE)
        assert [m.name for m in models] == ["ir.model", "res.partner", "res.users"]
        fields = await catalog.fields(INSTANCE, "res.partner")
        assert [f.name for f in fields] == ["display_name", "name", "parent_id"]
        assert fields[2].relation == "res.partner" and fields[0].stored is False
        asked = [r["body"] for r in server.requests if r["path"] == "/json/2/res.partner/fields_get"]
        assert len(asked) == 1 and "selection" in asked[0]["attributes"]
        assert await catalog.fields(INSTANCE, "res.partner") is fields  # kept: not read again
        assert len([r for r in server.requests if r["path"] == "/json/2/res.partner/fields_get"]) == 1
        assert await catalog.models(FOLDER) == "The folder's addons declare no model."
    finally:
        server.close()
