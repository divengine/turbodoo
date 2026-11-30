# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-040 Debug a Python script: a breakpoint, the stop, the call stack and variables, a step, the end.

Preconditions: debugpy (the ``[python]`` extra); a folder with ``invoice.py`` (``subtotal`` called by
``total``); this Python as the interpreter (``--python``); no settings.
Actions: ``turbodoo --python PY FOLDER/invoice.py``; go to line 5 (``amount = quantity * price``);
Ctrl+F8 (breakpoint); Ctrl+F9 (run); F8 (step over); Run > Clear all
breakpoints (Alt+R, C); Ctrl+F9 (go on to the end); Alt+X.
Expected: the program stops at line 5 and the Call stack shows ``subtotal`` called from ``total``, the
Variables show ``quantity = 2``; F8 stops at line 6; with no breakpoint left, Ctrl+F9 runs it to its end and the
Output shows what it printed and its exit; no process of the test is left (debugpy and the program).
"""
import sys
from pathlib import Path

from turbodoo.services.lsp import PythonSetup
from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (150, 44)
PROGRAM = '''import sys


def subtotal(quantity, price):
    amount = quantity * price
    return amount


def total(lines):
    result = 0
    for quantity, price in lines:
        result += subtotal(quantity, price)
    return result


print("total", total([(2, 10), (3, 5)]))
print("done", file=sys.stderr)
'''


async def test_debug_a_script(debugpy, box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    program = box.root / "invoice.py"
    program.write_text(PROGRAM, encoding="utf-8")
    app = TurbodooApp(program, python=PythonSetup(Path(sys.executable)))  # as --python gives it
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "def subtotal(quantity, price):")
        await pilot.press("ctrl+g")
        await until_on_screen(pilot, "Go to Line Number")
        await pilot.press("end", "backspace", "backspace", "backspace", "5", "enter")  # the field holds the line
        await until_on_screen(pilot, "5:1")
        await pilot.press("ctrl+f8", "ctrl+f9")
        await until(pilot, lambda: "subtotal  invoice.py:5" in screen(app), "the stop at line 5", timeout=60)
        await until_on_screen(pilot, "quantity = 2")
        checkpoint.pilot(app, "paused", "Stopped at the breakpoint: the call stack and the variables")
        await pilot.press("f8")
        await until(pilot, lambda: "subtotal  invoice.py:6" in screen(app), "the step to line 6")
        await pilot.press("alt+r")
        await until_on_screen(pilot, "Clear all breakpoints")
        await pilot.press("c", "ctrl+f9")  # Run > Clear all breakpoints, then on to the end
        await until(pilot, lambda: "total 35" in screen(app), "the program's output", timeout=30)
        checkpoint.pilot(app, "ended", "The program ran to its end; the Output shows what it printed")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit")
