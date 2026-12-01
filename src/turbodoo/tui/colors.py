# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/colors.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: an Odoo model as the sample, in Turbodoo's editor; the choice kept in Turbodoo's user preferences.
# The dialog and its mixin are TurboFrame's (turboframe.ui.colors); Turbodoo keeps its sample and its store.
"""Options > Colors: the colour theme, seen as it is chosen, and the colour depth.

The dialog and its mixin are TurboFrame's (``turboframe.ui.colors``): moving
through the themes paints the whole IDE in them, OK keeps the one chosen for
the next start, Cancel goes back to the one there was, and the colour depth
applies from the next start. Turbodoo gives them its store (the user's
preferences: ``palette`` and ``colors``) and its sample: an Odoo model in
Turbodoo's editor, painted by each theme.
"""

from __future__ import annotations

from pathlib import Path

from turboframe.ui.colors import DETECTED, ColorsDialog, PickButtons, depth_setting
from turboframe.ui.colors import ColorsMixin as _ColorsMixin

from turbodoo.services import preferences

__all__ = ["DETECTED", "SAMPLE", "ColorsDialog", "ColorsMixin", "PickButtons", "depth_setting"]

SAMPLE = """class LibraryBook(models.Model):  # a comment
    _name = "library.book"
    pages = fields.Integer(default=42)
    @api.depends("pages")"""


class ColorsMixin(_ColorsMixin):
    """Options > Colors in Turbodoo: kept in the user's preferences, with an Odoo model as the sample."""

    colors_store = preferences

    def colors_sample(self):
        from turbodoo.tui.editor import CodeEditor

        return CodeEditor(SAMPLE, path=Path("sample.py"), read_only=True)
