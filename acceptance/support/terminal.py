# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, acceptance/support/terminal.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: the turbodoo command; the launcher is looked for in the scripts folder first, as in divide
# 123da62ca5acc7ed99c7e9e0fd650757afb4fd0c.
"""turbodoo in a real terminal: what turbodoo's terminal tests start.

The terminal itself (tui-test), its fixture and the helpers (``start``, ``alt``, ``exit_code``) are
TurboFrame's (``turboframe.testing.terminal``). What tui-test 0.1.1 taught (Alt+key as one write, key names it
ignores, the program's own exit code) is written there.
"""
from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path


def turbodoo_command() -> str:
    """What the terminal and web tests start: ``$TURBODOO_ACCEPTANCE_COMMAND`` when set (a packaged binary,
    for the smoke tests before a release), else the installed ``turbodoo`` launcher: what a user runs."""
    given = os.environ.get("TURBODOO_ACCEPTANCE_COMMAND")
    if given:
        return given
    name = "turbodoo.exe" if os.name == "nt" else "turbodoo"
    # where pip puts the launcher: this Python's scripts folder (Scripts\ on Windows, bin/ elsewhere), or next to
    # the interpreter (a virtual environment's bin/); divide found the first on Windows (its #86)
    folders = [Path(sysconfig.get_path("scripts")), Path(sys.executable).parent]
    for folder in folders:
        if (folder / name).exists():
            return str(folder / name)
    raise RuntimeError(f"{name} not found in {', '.join(map(str, folders))}: install turbodoo in this environment "
                       "(pip install -e .)")

