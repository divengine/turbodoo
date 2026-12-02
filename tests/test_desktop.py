# SPDX-License-Identifier: GPL-3.0-or-later
"""The desktop features ported from Divide (#20): themes, Explorer file operations, Replace, Find in files.

A handful of regression cases on a small addon; the full workflow was also checked by hand in a real terminal.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from textual_vision.constants import Command

from helpers import dialog_ready, screen_text, wait_for
from turbodoo.services import preferences
from turbodoo.tui import themes
from turbodoo.tui.app import CM_FIND_IN_FILES, TurbodooApp
from turbodoo.tui.dialogs import DialogScreen, InputDialog
from turbodoo.tui.editor import theme_name
from turbodoo.tui.findfiles import FindResultsWindow

SIZE = (150, 40)
MODEL = 'from odoo import fields, models\n\n\nclass Loan(models.Model):\n    _name = "library.loan"\n    state = fields.Char(default="borrowed")\n'


@pytest.fixture
def addon(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "addons"
    (root / "library" / "models").mkdir(parents=True)
    (root / "library" / "__manifest__.py").write_text("{'name': 'Library'}\n", encoding="utf-8")
    (root / "library" / "models" / "loan.py").write_bytes(MODEL.encode())  # "\n" on every platform
    return root


def test_nine_themes_each_with_every_role():
    assert list(themes.THEMES) == ["turbo-pascal", "turbo-c", "free-pascal", "modern-dark", "phosphor-white",
                                   "phosphor-green", "phosphor-green-black", "phosphor-amber",
                                   "phosphor-amber-black"]
    for palette in themes.THEMES.values():
        assert all(palette.colour(role).startswith("#") for role in themes.UI_ROLES)
        assert palette.token_styles()["keyword"].color is not None  # Python's keywords have a colour


async def test_a_theme_paints_the_desktop_and_the_editor_and_is_kept(addon):
    app = TurbodooApp(addon / "library" / "models" / "loan.py", palette="phosphor-amber")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        assert app.theme == "phosphor-amber"
        assert app.editors()[0].editor.theme == theme_name(themes.get("phosphor-amber"))
        app.theme = "modern-dark"  # what Options > Colors does
        await pilot.pause()
        assert app.editors()[0].editor.theme == theme_name(themes.get("modern-dark"))
    preferences.set_value("palette", "free-pascal")
    assert TurbodooApp().theme == "free-pascal"  # the next start


async def answer(pilot, app, text: str) -> None:
    await wait_for(pilot, lambda: dialog_ready(app), what="a dialog")
    dialog = app.screen.dialog
    if isinstance(dialog, InputDialog):
        dialog.input.data = text
    await pilot.press("enter")
    await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")


async def test_rename_and_move_keep_the_editor_on_its_file(addon):
    path = addon / "library" / "models" / "loan.py"
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors() and app.explorer() is not None, what="the desktop")
        window, tree = app.editors()[0], app.explorer().explorer_tree
        await tree.reveal(path)
        await wait_for(pilot, lambda: tree.selected_path == path, what="the file under the bar")
        app.tree_action(tree, "rename")
        await answer(pilot, app, "lending.py")
        renamed = addon / "library" / "models" / "lending.py"
        await wait_for(pilot, lambda: window.path == renamed, what="the editor to follow the rename")
        assert renamed.read_text(encoding="utf-8") == MODEL and not path.exists()
        target = addon / "library" / "wizard"
        target.mkdir()
        await app.transfer(tree, renamed, target, copy=False)
        assert window.path == target / "lending.py" and window.title == "library/wizard/lending.py"


async def test_deleting_a_file_with_unsaved_changes_warns_and_keeps_the_window(addon):
    path = addon / "library" / "models" / "loan.py"
    app = TurbodooApp(path)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors() and app.explorer() is not None, what="the desktop")
        window, tree = app.editors()[0], app.explorer().explorer_tree
        window.editor.insert("# mine\n", (0, 0))
        await tree.reveal(path)
        await wait_for(pilot, lambda: tree.selected_path == path, what="the file under the bar")
        app.tree_action(tree, "delete")
        await wait_for(pilot, lambda: dialog_ready(app), what="the question")
        assert "unsaved changes" in app.screen.dialog._text
        await pilot.press("y")
        await wait_for(pilot, lambda: not path.exists(), what="the delete")
        assert app.editors() == [window] and window.editor.text.startswith("# mine")


async def test_replace_all_without_prompt_is_one_undo(addon):
    app = TurbodooApp(addon / "library" / "models" / "loan.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the editor")
        window = app.editors()[0]
        app.search_text, app.search_replacement, app.last_search = "loan", "lend", "replace"
        app.search_options.prompt = False
        app.search_options.entire_scope = True
        await app.search(window, first=True, change_all=True)
        assert "library.lend" in window.editor.text and "class lend(" in window.editor.text  # case ignored, text as typed
        window.editor.undo()
        assert window.editor.text == MODEL


async def test_find_in_files_lists_matches_and_goes_to_one(addon):
    (addon / "library" / "models" / "other.py").write_text('STATE = "borrowed"\n', encoding="utf-8")
    loan = addon / "library" / "models" / "loan.py"
    loan.write_bytes(MODEL.replace("\n", "\r\n").encode())  # a file with CRLF newlines
    app = TurbodooApp(addon)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the desktop")
        app.run_command(CM_FIND_IN_FILES)  # Search > Find in files
        await wait_for(pilot, lambda: dialog_ready(app), what="the dialog")
        app.screen.dialog.query_input.data = "borrowed"
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.find_results_window(), FindResultsWindow)
                       and len(app.find_results_window().items) == 3, what="the results")
        results = app.find_results_window()
        assert results.items[1].text.startswith("library/models/loan.py(6):")
        results.activate(1)
        await wait_for(pilot, lambda: app.editors(), what="the file at the match")
        assert app.editors()[0].editor.selected_text == "borrowed"


async def test_find_in_files_says_when_a_bound_stopped_it(addon, monkeypatch):
    """A search that reaches its bound in seconds says so (TurboFrame's bounds, Turbodoo's masks' example)."""
    import turboframe.ui.findfiles as findfiles

    monkeypatch.setattr(findfiles, "MAX_SECONDS", 0.0)
    app = TurbodooApp(addon)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the desktop")
        app.run_command(CM_FIND_IN_FILES)
        await wait_for(pilot, lambda: dialog_ready(app), what="the dialog")
        assert "*.py;*.xml" in screen_text(app)
        app.screen.dialog.query_input.data = "borrowed"
        await pilot.press("enter")
        await wait_for(pilot, lambda: any("stopped after 0 seconds" in n.message for n in app._notifications),
                       what="the bound said")
        await wait_for(pilot, lambda: isinstance(app.find_results_window(), FindResultsWindow), what="the results")


async def test_options_colors_previews_cancels_and_keeps_the_choice(addon):
    """Options > Colors (TurboFrame's dialog): Turbodoo's sample, a preview per theme, Cancel goes back, OK
    keeps the theme and the depth in the user's preferences."""
    from turbodoo.tui.app import CM_COLORS
    from turbodoo.tui.colors import ColorsDialog
    from turbodoo.tui.editor import CodeEditor

    preferences.save({})
    app = TurbodooApp(addon, palette="turbo-pascal")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the desktop")
        app.run_command(CM_COLORS)
        await wait_for(pilot, lambda: dialog_ready(app) and isinstance(app.screen.dialog, ColorsDialog),
                       what="the Colors dialog")
        dialog = app.screen.dialog
        assert isinstance(dialog.sample, CodeEditor) and "library.book" in dialog.sample.text
        await wait_for(pilot, lambda: dialog.current is dialog.themes, what="the themes as the current control")
        await pilot.press("down")
        await wait_for(pilot, lambda: app.theme == "turbo-c", what="the preview")
        await pilot.press("escape")
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")
        assert app.theme == "turbo-pascal" and "palette" not in preferences.load()

        app.run_command(CM_COLORS)
        await wait_for(pilot, lambda: dialog_ready(app) and isinstance(app.screen.dialog, ColorsDialog),
                       what="the Colors dialog again")
        dialog = app.screen.dialog
        await wait_for(pilot, lambda: dialog.current is dialog.themes, what="the themes as the current control")
        await pilot.press("down")
        await wait_for(pilot, lambda: app.theme == "turbo-c", what="the preview")
        await pilot.press("enter")  # OK, the default button
        await wait_for(pilot, lambda: not isinstance(app.screen, DialogScreen), what="the dialog to close")
        assert app.theme == "turbo-c"
    assert preferences.load()["palette"] == "turbo-c" and preferences.load()["colors"] == "auto"


def test_the_explorer_marks_an_addons_files():
    from turbodoo.tui import icons

    palette = themes.get("turbo-pascal")
    assert icons.mark_for(Path("__manifest__.py"), palette) == ("&", palette.hex("lightred"))
    assert icons.mark_for(Path("views.xml"), palette) == ("<", palette.hex("lightcyan"))
    assert icons.mark_for(Path("ir.model.access.csv"), palette) == (",", palette.hex("lightgreen"))
    assert icons.mark_for(Path("es.po"), palette)[0] == '"'
    assert icons.mark_for(Path("loan.py"), palette)[0] == "@"  # TurboFrame's own
    assert icons.mark_for(Path("unknown.bin"), palette) == ("-", palette.hex("lightgray"))


async def test_the_desktop_numbers_windows_cycles_them_and_shows_busy(addon):
    """TurboFrame's DesktopApp with Turbodoo's windows: Alt+number brings a window up (with Turbodoo's frames),
    F6 and Shift+F6 cycle them, and busy() shows its label in the status line while its block runs."""
    app = TurbodooApp(addon / "library" / "models" / "loan.py")
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors() and app.explorer() is not None and app.outline() is not None,
                       what="the desktop")
        numbered = {w.number: w for w in app.windows() if w.number}
        assert len(numbered) >= 2 and app.free_number() not in numbered
        for number, window in sorted(numbered.items()):
            await pilot.press(f"alt+{number}")
            await wait_for(pilot, lambda: app.active_window() is window and window.frame.active,
                           what=f"window {number} on top, with the active frame")
            assert all(not w.frame.active for w in app.windows() if w is not window and w.frame is not None)
        desktop = app.desktop
        bottom = desktop._z_order[0]
        await pilot.press("f6")
        await wait_for(pilot, lambda: app.active_window() is bottom, what="F6: the bottom window up")
        top = desktop._z_order[-1]
        await pilot.press("shift+f6")
        await wait_for(pilot, lambda: app.active_window() is not top and desktop._z_order[0] is top,
                       what="Shift+F6: the top window down")
        from helpers import screen_text

        with app.busy("Indexing"):
            assert app.status_line.busy_label == "Indexing"
            await wait_for(pilot, lambda: "Indexing" in screen_text(app).splitlines()[-1], what="the busy label")
        assert app.status_line.busy_label is None
        await wait_for(pilot, lambda: "Indexing" not in screen_text(app).splitlines()[-1], what="the label gone")
