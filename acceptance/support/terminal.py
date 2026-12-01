# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/terminal.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: the turbodoo command.
"""turbodoo in a real terminal: what turbodoo's terminal tests start.

The terminal itself (tui-test), its fixture and the helpers (``start``, ``alt``, ``exit_code``) are
TurboFrame's (``turboframe.testing.terminal``). What tui-test 0.1.1 taught (Alt+key as one write, key names it
ignores, the program's own exit code) is written there.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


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

