# SPDX-License-Identifier: GPL-3.0-or-later
"""Interface texts, marked for translation from the start.

Texts are written in English and marked ``_("...")``. No catalogue is shipped
yet, so ``_`` returns the text unchanged; adding catalogues later needs no
change in the code that uses it (docs/architecture/reuse-study.md, section 6).
"""

from __future__ import annotations

import gettext
from pathlib import Path

DOMAIN = "turbodoo"
LOCALE_DIR = Path(__file__).parent / "locale"

_translation = gettext.translation(DOMAIN, localedir=LOCALE_DIR, fallback=True)


def _(text: str) -> str:
    return _translation.gettext(text)


def ngettext(singular: str, plural: str, n: int) -> str:
    return _translation.ngettext(singular, plural, n)
