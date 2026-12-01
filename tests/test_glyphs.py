# SPDX-License-Identifier: GPL-3.0-or-later
"""Every decorative character Turbodoo draws itself is ASCII or in Turbo Vision's own set (CP437):
TurboFrame's glyph policy (``turboframe.text.check_glyphs``) on Turbodoo's sources.

A Turbo Vision screen is a grid of cells: a character some terminal or font
draws two cells wide, or not at all, shifts its line and breaks the frames.
This rule is for Turbodoo's **own** strings only. Data (Odoo values, file
names) keeps its Unicode and is never checked or changed by it.
"""

from __future__ import annotations

from turboframe.text import check_glyphs

from helpers import SRC


def test_only_ascii_and_cp437_glyphs_in_turbodoos_own_strings():
    assert check_glyphs(SRC) == []
