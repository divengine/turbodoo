# SPDX-License-Identifier: GPL-3.0-or-later
"""Git for the open folder (UI-independent): TurboFrame's git service (``turboframe.git``).

Turbodoo runs the ``git`` of the system for everything, as a person would in a
terminal: TurboFrame's service reads what git prints in its machine formats
(``status --porcelain=v2``, ``log`` with separators) and lets git do every
change (``add``, ``restore --staged``, ``commit``), with its output line by line.

git never asks anything here: there is no terminal to answer it. Its own
prompts and pagers are off (``turboframe.process.quiet_env``) and, on Linux and
macOS, it runs in a session of its own, so ssh cannot ask for a passphrase on
Turbodoo's screen: a remote that needs one fails and says so.

The service also has what Turbodoo's interface does not offer (discard,
switch, branches, remotes, merge, stashes, amend): Turbodoo's windows only
read, stage, unstage and make new commits (``tests/test_git.py`` checks it).
"""

from __future__ import annotations

from turboframe.git import *  # noqa: F401,F403 (the service the interface uses)
from turboframe.git import __all__  # noqa: F401
