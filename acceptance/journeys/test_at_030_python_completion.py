# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-030 Python completion through the language server, asked with Ctrl+Space and with Edit > Complete.

Preconditions: basedpyright (the ``[python]`` extra); a folder with ``fields_demo.py``, which defines a
class ``Fields`` with the methods ``Char`` and ``Chars``, and ``use.py``, which imports it; no settings.
Actions: ``turbodoo FOLDER/use.py``; go to the last line; type ``Fields.Ch``; Esc (the list that may have opened by
itself); Ctrl+Space; Esc; Edit > Complete (Alt+E, O); Enter; F2; Alt+X.
Expected: each request shows a list with ``Char`` (not "did not answer in time"); Enter writes ``Fields.Char``;
saved with F2, the file ends with ``Fields.Char`` (no space typed by Ctrl+Space); Turbodoo exits and leaves no
language server behind.
"""
from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (120, 34)


def no_answer(app) -> str:
    """TurboFrame's message when the server did not answer an explicit completion in time, or ""."""
    return next((str(n.message) for n in app._notifications if "did not answer in time" in str(n.message)), "")


async def test_completion_with_ctrl_space_and_the_menu(language_server, box, monkeypatch, evidence, checkpoint,
                                                      no_process_left):
    box.apply(monkeypatch)
    (box.root / "fields_demo.py").write_text(
        "class Fields:\n    def Char(self):\n        return 1\n\n    def Chars(self):\n        return 2\n",
        encoding="utf-8")
    use = box.root / "use.py"
    use.write_text("from fields_demo import Fields\n\n", encoding="utf-8")
    app = TurbodooApp(use)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "from fields_demo import Fields")
        await pilot.press("down", "down", *"Fields.Ch")
        # typed before the server is ready, the list may not open by itself: Ctrl+Space waits for the server to
        # start, then for its answer: TurboFrame's COMPLETION_TIMEOUT and one COMPLETION_RETRY (#69), after which
        # it says the server did not answer instead of showing nothing
        await pilot.press("escape", "ctrl+space")
        await until(pilot, lambda: "Chars" in screen(app) or no_answer(app), "the list after Ctrl+Space",
                    timeout=90)
        assert not no_answer(app), f"no list after Ctrl+Space: {no_answer(app)}"
        checkpoint.pilot(app, "ctrl-space", "Ctrl+Space lists the names that begin with Ch")
        await pilot.press("escape")
        await until(pilot, lambda: "Chars" not in screen(app), "the list closed")
        await pilot.press("alt+e")
        await until_on_screen(pilot, "Complete")
        await pilot.press("o")
        await until(pilot, lambda: "Chars" in screen(app) or no_answer(app), "the list after Edit > Complete",
                    timeout=30)
        assert not no_answer(app), f"no list after Edit > Complete: {no_answer(app)}"
        await pilot.press("enter")
        await until(pilot, lambda: "Fields.Char" in screen(app) and "Chars" not in screen(app), "Char accepted")
        await pilot.press("f2")
        # on disk: what was typed and accepted, with no space from Ctrl+Space nor from the menu
        await until(pilot, lambda: use.read_text(encoding="utf-8").endswith("\nFields.Char\n")
                    or use.read_text(encoding="utf-8").endswith("\nFields.Char"), "use.py saved with Fields.Char")
        checkpoint.pilot(app, "accepted", "Enter wrote Fields.Char, saved with F2")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit")
