# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, packaging/divide_main.py, dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: turbodoo's command; the binary also runs debugpy's adapter (``turbodoo -m debugpy.adapter``); the user's
# LD_LIBRARY_PATH back for the programs it starts (turbodoo.frozen).
"""What the standalone binary runs: the same ``turbodoo`` command pip installs.

Turbodoo starts debugpy's adapter as ``<its Python> -m debugpy.adapter``; in the binary that Python is the
binary itself, so ``-m debugpy.adapter`` runs the adapter it carries instead of the command line."""

import runpy
import sys

from turbodoo.frozen import restore_environment

if __name__ == "__main__":
    restore_environment()  # the programs Turbodoo starts get the user's LD_LIBRARY_PATH, not the binary's
    if sys.argv[1:3] == ["-m", "debugpy.adapter"]:
        sys.argv = [sys.argv[0], *sys.argv[3:]]
        runpy.run_module("debugpy.adapter", run_name="__main__", alter_sys=True)
    else:
        from turbodoo.cli.main import entry_point

        entry_point()
