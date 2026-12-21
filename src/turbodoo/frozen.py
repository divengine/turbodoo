# SPDX-License-Identifier: GPL-3.0-or-later
"""What the standalone binary (PyInstaller, one file) changes in its own environment, and undoes for the programs it
starts.

On Linux the binary's bootloader puts its unpacked libraries first in ``LD_LIBRARY_PATH`` and keeps the user's value
in ``LD_LIBRARY_PATH_ORIG``. Every program Turbodoo starts (git, the language server, the program being debugged,
an Odoo shell, docker, ssh) would inherit it and could load the binary's libraries instead of its own.
``restore_environment`` gives them the user's value back; the binary itself has already loaded what it needs.
"""

from __future__ import annotations

import os
import sys
from collections.abc import MutableMapping
from pathlib import Path

LIBRARY_PATH = "LD_LIBRARY_PATH"


def restore_environment(environ: MutableMapping[str, str] | None = None, *, frozen: bool | None = None) -> None:
    """In the binary, ``LD_LIBRARY_PATH`` as the user had it (unset if they had none). Elsewhere, nothing."""
    environ = os.environ if environ is None else environ
    if not (getattr(sys, "frozen", False) if frozen is None else frozen):
        return
    original = environ.pop(LIBRARY_PATH + "_ORIG", None)
    if original is not None:
        environ[LIBRARY_PATH] = original
    else:
        environ.pop(LIBRARY_PATH, None)


def licenses_folder() -> Path | None:
    """The license texts the binary carries (packaging/licenses.py), or None where Turbodoo was installed as a
    Python package: each installed package carries its own."""
    folder = Path(__file__).resolve().parent / "licenses"
    return folder if (folder / "README.txt").is_file() else None
