# SPDX-License-Identifier: GPL-3.0-or-later
"""Local source files: read them without altering a byte, save them without losing one. TurboFrame's
(``turboframe.files``), the code this module held, its messages in TurboFrame's language.

Saving a file of the folder the user opened is the editor's ordinary work. It has nothing to do with
changing records in an Odoo database.

- A file is opened only if it is UTF-8 text; binary or non-UTF-8 files are refused with a reason.
- A save writes a temporary file next to the target, then replaces it, keeping the permissions.
- A save first checks that the file on disk is still the one that was opened (``ChangedOnDisk``).
"""

from __future__ import annotations

from turboframe.files import *  # noqa: F401,F403
from turboframe.files import __all__  # noqa: F401
