# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-001 Edit a file, save it, and find it saved when the folder is opened again.

Preconditions: a folder with one Python file, ``hello.py``, holding ``x = 1``; no settings.
Actions: ``turbodoo FOLDER/hello.py``; type ``# note`` and Enter at the start; F2; Alt+X; open it again.
Expected: the window names ``hello.py``; after F2 the file on disk starts with ``# note``; Turbodoo
exits; opened again, the screen shows ``# note`` with no unsaved mark; no process of the test is left.
"""
from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (120, 34)


async def test_edit_save_and_reopen(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    hello = box.root / "hello.py"
    hello.write_text("x = 1\n", encoding="utf-8")

    app = TurbodooApp(hello)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "hello.py")
        await until_on_screen(pilot, "x = 1")
        checkpoint.pilot(app, "opened", "Turbodoo opened hello.py in its folder")
        await pilot.press(*"# note", "enter")
        await until_on_screen(pilot, "# note")
        await pilot.press("f2")
        await until(pilot, lambda: hello.read_text(encoding="utf-8") == "# note\nx = 1\n", "hello.py saved on disk")
        checkpoint.pilot(app, "saved", "F2 saved the new first line to hello.py")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit after Alt+X")

    again = TurbodooApp(hello)
    async with again.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "# note")
        assert "*" not in [line for line in screen(again).splitlines() if "hello.py" in line][0]
        checkpoint.pilot(again, "reopened", "Opened again, hello.py shows the saved line, with no unsaved mark")
        await pilot.press("alt+x")
        await until(pilot, lambda: not again.is_running, "Turbodoo to exit after Alt+X")
