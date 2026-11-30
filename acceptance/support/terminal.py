# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/terminal.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: the turbodoo command.
"""turbodoo in a real terminal, through Microsoft's tui-test (Python binding, ``tui-test==0.1.1``).

tui-test starts the program in a pseudo-terminal (ConPTY on Windows) and keeps a terminal emulator
of its own on the other side, so a test sends real key sequences and reads the screen a terminal
would show. Its locators wait for what they look for, up to a deadline: no fixed sleeps.

What the proof of concept found about it (Linux, 0.1.1):
- ``press("Alt+x")`` sends the right bytes (``ESC x``), but turbodoo sees Esc, then ``x``: send the
  sequence in one write instead, :func:`alt`.
- A key name it does not know (``ctrl+end`` instead of ``Ctrl+End``) is ignored without an error.
- The program's own exit code is ``(await tt.state()).exited``; ``get_exit_code`` is a shell
  command's.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import tui_test

COLS, ROWS = 120, 34


def turbodoo_command() -> str:
    """What the terminal tests start: ``$TURBODOO_ACCEPTANCE_COMMAND`` when set (a packaged binary,
    for the smoke tests before a release), else the installed ``turbodoo`` entry point next to this
    Python: what a user runs."""
    given = os.environ.get("TURBODOO_ACCEPTANCE_COMMAND")
    if given:
        return given
    folder = Path(sys.executable).parent
    name = "turbodoo.exe" if os.name == "nt" else "turbodoo"
    path = folder / name
    if not path.exists():
        raise RuntimeError(f"{path} not found: install turbodoo in this environment (pip install -e .)")
    return str(path)


async def start(tt: tui_test.TuiTest, box, *args: str) -> None:
    await tt.run(turbodoo_command(), *args, cols=COLS, rows=ROWS, cwd=str(box.root), env=box.env())


async def alt(tt: tui_test.TuiTest, key: str) -> None:
    """Alt+key as one write, as a terminal sends it."""
    await tt.write("\x1b" + key)


async def exit_code(tt: tui_test.TuiTest) -> int | None:
    return (await tt.state()).exited
