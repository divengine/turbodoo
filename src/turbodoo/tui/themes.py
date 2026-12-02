# SPDX-License-Identifier: GPL-3.0-or-later
"""Colour themes: TurboFrame's (``turboframe.ui.themes``), with what is Turbodoo's own.

The palettes, the roles, the colours and their logic are TurboFrame's: this module re-exports them, so the
interface keeps saying ``themes.current()``, ``themes.THEMES`` and the rest. Turbodoo adds what is its own:

- the token kinds of Textual's tree-sitter highlight queries (``treesitter_tokens()``, TurboFrame's table, which
  is the one Turbodoo had), registered when this module is imported;
- its CSS variables' prefix, ``$turbodoo-<role>``, kept beside TurboFrame's ``$tf-<role>``.
"""

from __future__ import annotations

from turboframe.ui import themes as _tf
from turboframe.ui.themes import *  # noqa: F401,F403 (the palettes, roles and functions the interface uses)

_tf.add_css_alias("turbodoo")
_tf.treesitter_tokens()  # the capture names of Textual's tree-sitter queries: the table Turbodoo had, now TurboFrame's
