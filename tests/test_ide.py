# SPDX-License-Identifier: GPL-3.0-or-later
"""The editor workflow of #13 on a small Odoo addon: open the folder, explore, edit, navigate, save.

A few focused cases that catch regressions in what a developer does every
minute; the full workflow was also checked by hand in a real terminal.
"""

from __future__ import annotations

import os
import stat
import sys

import pytest

from helpers import dialog_ready, wait_for
from turbodoo.core.pysymbols import innermost, outline
from turbodoo.services.files import ChangedOnDisk, FileProblem, read_source, write_source
from turbodoo.tui.app import TurbodooApp, addons_root
from turbodoo.tui.dialogs import DialogScreen
from turbodoo.tui.editor import EditorWindow
from turbodoo.tui.explorer import MemberEntry

SIZE = (150, 40)
MODEL = '''from odoo import api, fields, models


class LibraryBook(models.Model):
    _name = "library.book"
    _description = "Book"

    name = fields.Char(required=True)
    author_id = fields.Many2one("res.partner", string="Autor (é)")
    tag_ids = fields.Many2many(comodel_name="library.tag")

    @api.depends("name")
    def _compute_display_name(self):
        for book in self:
            book.display_name = book.name

    def action_borrow(self, partner, *, days=14):
        return True


class ResPartner(models.Model):
    _inherit = "res.partner"

    book_ids = fields.One2many("library.book", "author_id")


class Wizard(models.TransientModel):
    _name = "library.wizard"


def helper():
    pass
'''


@pytest.fixture
def addon(tmp_path):
    root = tmp_path.resolve() / "addons"  # as Turbodoo shows it (macOS: /private/var; Windows: long names)
    module = root / "library"
    (module / "models").mkdir(parents=True)
    (module / "__manifest__.py").write_text("{'name': 'Library', 'depends': ['base']}\n", encoding="utf-8")
    (module / "__init__.py").write_text("from . import models\n", encoding="utf-8")
    (module / "models" / "__init__.py").write_text("from . import library_book\n", encoding="utf-8")
    (module / "models" / "library_book.py").write_text(MODEL, encoding="utf-8")
    return root


# ---------------------------------------------------------------- symbols
def test_odoo_symbols_from_ast():
    result = outline(MODEL)
    book, partner, wizard, helper = result.symbols
    assert (book.kind, book.label) == ("model", "LibraryBook [library.book]")
    assert (partner.label, wizard.kind, helper.kind) == ("ResPartner (inherits res.partner)", "transient", "function")
    labels = [s.label for s in book.children]
    assert labels == ["_name = 'library.book'", "_description = 'Book'", "name: Char",
                      "author_id: Many2one → res.partner", "tag_ids: Many2many → library.tag",
                      "_compute_display_name(self) @depends", "action_borrow(self, partner, *, days)"]
    method = book.children[5]
    assert (method.row, method.column) == (12, 8)  # 0-based, where the name is
    assert [s.name for s in innermost(result.symbols, 14)] == ["LibraryBook", "_compute_display_name"]


def test_a_syntax_error_is_reported_not_raised():
    result = outline("class A(models.Model):\n    def x(self)\n")
    assert result.symbols == [] and result.error.startswith("line 2")


# ---------------------------------------------------------------- files
def test_files_round_trip_without_changing_a_byte(tmp_path):
    path = tmp_path / "crlf.py"
    path.write_bytes("x = 'é'\r\ny = 2\r\n".encode())
    os.chmod(path, 0o640)
    source = read_source(path)
    saved = write_source(path, source.text + "z = 3\r\n", expected=source.stamp)
    assert path.read_bytes() == "x = 'é'\r\ny = 2\r\nz = 3\r\n".encode()
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert [p.name for p in tmp_path.iterdir()] == ["crlf.py"]  # no temporary file left
    path.write_text("changed elsewhere\n", encoding="utf-8")
    os.utime(path, ns=(saved.stamp.mtime_ns + 10**9, saved.stamp.mtime_ns + 10**9))
    with pytest.raises(ChangedOnDisk):
        write_source(path, "mine\n", expected=saved.stamp)
    assert path.read_text(encoding="utf-8") == "changed elsewhere\n"


def test_non_utf8_and_binary_files_are_refused(tmp_path):
    latin = tmp_path / "latin.py"
    latin.write_bytes(b'name = "Jos\xe9"\n')
    binary = tmp_path / "blob.py"
    binary.write_bytes(b"\x00\x01\x02")
    for path, words in ((latin, "not UTF-8"), (binary, "binary")):
        with pytest.raises(FileProblem, match=words):
            read_source(path)


def test_a_file_opens_its_addons_folder(addon):
    assert addons_root(addon / "library" / "models" / "library_book.py") == addon


# ---------------------------------------------------------------- the TUI
def node_for(tree, path):
    """The Explorer's row for a folder or a file (not one of its symbols)."""
    return next((n for n in list(tree._tree_nodes.values())
                 if n.data is not None and n.data.path == path and not isinstance(n.data, MemberEntry)), None)


def editor_of(app) -> EditorWindow:
    [window] = app.editors()
    return window


async def test_explorer_member_opens_the_file_at_the_method_then_edit_and_save(addon):
    app = TurbodooApp(addon)
    path = addon / "library" / "models" / "library_book.py"
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None and app.outline() is not None, what="the desktop")
        tree = app.explorer().explorer_tree
        tree.focus()
        for part in (addon / "library", addon / "library" / "models", path):  # unfold down to the file's symbols
            await wait_for(pilot, lambda: node_for(tree, part) is not None, what=part.name)
            node = node_for(tree, part)
            tree.move_cursor(node)
            await pilot.press("right")
            await wait_for(pilot, lambda: node.is_expanded and node.children, what=f"{part.name} unfolded")
        model = tree.cursor_node.children[0]
        tree.move_cursor(model)
        await pilot.press("right")  # several classes: each unfolds on demand
        await wait_for(pilot, lambda: model.is_expanded, what="the model unfolded")
        method = next(c for c in model.children if isinstance(c.data, MemberEntry)
                      and c.data.member.name == "action_borrow")
        tree.move_cursor(method)
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = editor_of(app)
        assert window.path == path and window.editor.cursor_location[0] == 16
        assert window.editor.selected_text == "action_borrow"
        assert window.editor.language == "python"

        await pilot.press("end", "enter")  # auto-indent inside the method
        await pilot.press(*"pass")
        assert window.dirty and window.frame.indicator.startswith("*")  # Borland: "* 18:13" on the frame
        await pilot.press("f2")
        await wait_for(pilot, lambda: not window.dirty, what="the save")
        assert "    def action_borrow(self, partner, *, days=14):\n        pass\n" in path.read_text(encoding="utf-8")
        assert window.frame.indicator.startswith(" ")


async def test_outline_follows_edits_and_enter_goes_to_the_symbol(addon):
    app = TurbodooApp(addon / "library" / "models" / "library_book.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors() and app.outline().source is not None, what="file and outline")
        window, outline_window = editor_of(app), app.outline()
        assert outline_window.lines[:2] == ["M LibraryBook [library.book]", "  a _name = 'library.book'"]
        window.editor.insert("\n\nclass Shelf(models.Model):\n    _name = 'library.shelf'\n",
                             window.editor.document.end)
        await wait_for(pilot, lambda: any("Shelf [library.shelf]" in line for line in outline_window.lines),
                       what="the outline to follow the edit")
        tree = outline_window.outline_tree
        row = next(i for i, line in enumerate(outline_window.lines) if "helper()" in line)
        tree.cursor_line = row
        tree.focus()
        await pilot.press("enter")
        await wait_for(pilot, lambda: window.editor.cursor_location[0] == 30, what="the jump to helper")
        assert window.editor.selected_text == "helper"


async def test_closing_with_unsaved_changes_asks_and_cancel_keeps_the_text(addon):
    path = addon / "library" / "models" / "library_book.py"
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = editor_of(app)
        window.editor.focus()
        await pilot.press(*"# note")
        await pilot.press("alt+f3")
        await wait_for(pilot, lambda: dialog_ready(app), what="the question")
        assert "has been modified" in app.screen.dialog._text
        await pilot.press("escape")  # Cancel
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen))
        assert app.editors() == [window] and window.dirty
        await pilot.press("alt+x")
        await wait_for(pilot, lambda: dialog_ready(app), what="the question on exit")
        await pilot.press("n")  # No: discard
        await wait_for(pilot, lambda: app.return_code is not None, what="the exit")
    assert path.read_text(encoding="utf-8") == MODEL  # nothing written


async def test_a_file_changed_on_disk_is_not_overwritten_without_asking(addon):
    path = addon / "library" / "models" / "library_book.py"
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = editor_of(app)
        window.editor.insert("# mine\n", (0, 0))
        path.write_text(MODEL + "# theirs\n", encoding="utf-8")  # another program, meanwhile
        os.utime(path, ns=(window.stamp.mtime_ns + 10**9, window.stamp.mtime_ns + 10**9))
        await pilot.press("f2")
        await wait_for(pilot, lambda: dialog_ready(app), what="the question")
        assert "was changed by another program" in app.screen.dialog._text
        await pilot.press("escape")  # Cancel: the disk's version stays
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen))
        assert path.read_text(encoding="utf-8").endswith("# theirs\n") and window.dirty
        await pilot.press("f2")
        await wait_for(pilot, lambda: dialog_ready(app), what="the question again")
        await pilot.press("o")  # Overwrite
        await wait_for(pilot, lambda: not window.dirty, what="the save")
    assert path.read_text(encoding="utf-8") == "# mine\n" + MODEL


async def test_a_file_with_crlf_newlines_is_edited_and_saved_with_them(addon):
    path = addon / "library" / "models" / "library_book.py"
    path.write_bytes(MODEL.replace("\n", "\r\n").encode())
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = editor_of(app)
        await wait_for(pilot, lambda: window.editor.has_focus, what="the editor's focus")
        window.editor.go_to(1)
        await pilot.press("end", "enter", *"x = 1")
        await pilot.press("f2")
        await wait_for(pilot, lambda: not window.dirty, what="the save")
    data = path.read_bytes()
    assert b"x = 1\r\n" in data and data.count(b"\n") == data.count(b"\r\n") == MODEL.count("\n") + 1


async def test_find_selects_the_next_match(addon):
    app = TurbodooApp(addon / "library" / "models" / "library_book.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = editor_of(app)
        window.editor.focus()
        await pilot.press("ctrl+f")
        # the dialog's screen is pushed before its line is mounted and focused: keys sent earlier are lost (#25)
        await wait_for(pilot, lambda: dialog_ready(app), what="Find")
        await find_line_selected(pilot, app)
        await pilot.press(*"library.tag", "enter")
        await wait_for(pilot, lambda: window.editor.selected_text == "library.tag", what="the match")
        assert window.editor.cursor_location[0] == 9


async def test_a_double_click_in_the_outline_goes_to_the_symbol(addon):
    app = TurbodooApp(addon / "library" / "models" / "library_book.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors() and app.outline().source is not None, what="file and outline")
        window, outline_window = editor_of(app), app.outline()
        tree = outline_window.outline_tree
        row = next(i for i, line in enumerate(outline_window.lines) if "action_borrow" in line)
        # a slow runner may take longer between the two clicks than a double click allows: try again then
        for _attempt in range(3):
            await pilot.click(tree, offset=(8, row - int(tree.scroll_offset.y)), times=2)
            try:
                await wait_for(pilot, lambda: window.editor.cursor_location[0] == 16, timeout=4, what="the jump")
                break
            except AssertionError:
                continue
        assert window.editor.cursor_location[0] == 16
        assert window.editor.selected_text == "action_borrow"


async def find_line_selected(pilot, app) -> None:
    """Find's line selects its text once the dialog has refreshed: a key typed before would be selected and the
    next one would replace it (a slow Windows runner saved "ibrary.tag")."""
    await pilot.pause()  # the dialog's pending callbacks (its select_all among them) run
    line = app.screen.dialog.query_input
    await wait_for(pilot, lambda: line._sel_start == 0 and line._sel_end == len(line.data), what="Find's line selected")


async def test_finds_history_is_kept_in_the_preferences_and_offered_again(addon):
    """The input lines' histories are TurboFrame's (turboframe.ui.history), in Turbodoo's preferences file under
    "history": what was found is there after Find, and a later Find offers it again (Down opens the list)."""
    from turbodoo.services import preferences

    app = TurbodooApp(addon / "library" / "models" / "library_book.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        editor_of(app).editor.focus()
        await pilot.press("ctrl+f")
        await wait_for(pilot, lambda: dialog_ready(app), what="Find")
        await find_line_selected(pilot, app)  # Find selects its line after its first refresh: type after that
        await pilot.press(*"library.tag", "enter")
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="Find to close")
    saved = preferences.load().get("history", {})
    assert any("library.tag" in values for values in saved.values()), saved

    again = TurbodooApp(addon / "library" / "models" / "library_book.py")
    async with again.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: again.editors(), what="the editor")
        editor_of(again).editor.focus()
        await pilot.press("ctrl+f")
        await wait_for(pilot, lambda: dialog_ready(again), what="Find")
        await pilot.press("end", *["backspace"] * 30, "down")  # an empty line, then its history
        await wait_for(pilot, lambda: "library.tag" in "\n".join(
            strip.text for strip in again.screen._compositor.render_strips()), what="the history's list")


async def test_typing_in_a_file_dialog_replaces_the_proposed_name(addon):
    """File > Save as proposes the file's name, selected: typing replaces it (TurboFrame's file dialog does so
    only when the application asks, FileDialog.SELECT_NAME, which turbodoo.tui.dialogs sets)."""
    from turbodoo.tui.dialogs import FileDialog

    app = TurbodooApp(addon / "library" / "models" / "library_book.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        editor_of(app).editor.focus()
        await pilot.press("alt+f")
        await wait_for(pilot, lambda: app.screen.query("MenuBox"), what="the File menu")
        await pilot.press("a")  # Save ~a~s...
        try:
            await wait_for(pilot, lambda: dialog_ready(app) and isinstance(app.screen.dialog, FileDialog), what="Save as")
        except AssertionError:  # DIAGNOSTIC (temporary): where Save as stops on Windows, Python 3.11
            screen = app.screen
            dlg = getattr(screen, "dialog", None)
            raise AssertionError(f"screen={screen!r} stack={app.screen_stack!r} dialog={dlg!r} "
                                 f"mounted={getattr(dlg, 'is_mounted', None)} ready={getattr(dlg, 'ready', None)} "
                                 f"focused={screen.focused!r} focused_mounted={getattr(screen.focused, 'is_mounted', None)} "
                                 f"app.focused={app.focused!r} workers={list(app.workers)!r}") from None
        dialog = app.screen.dialog
        await wait_for(pilot, lambda: dialog.input.data == "library_book.py" and dialog.input._sel_start == 0
                       and dialog.input._sel_end == len("library_book.py"), what="the proposed name, selected")
        await pilot.press(*"copy.py")
        await wait_for(pilot, lambda: dialog.input.data == "copy.py", what="the name typed over the proposed one")
        await pilot.press("escape")
