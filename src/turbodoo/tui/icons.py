# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/icons.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: the marks of an Odoo addon's files (Python, XML views, CSV access rights, PO translations,
# the manifest) instead of Div's and PHP's; no template-language lookup.
# The marks, their modes and mark_for are TurboFrame's (turboframe.ui.icons); Turbodoo adds its file types.
"""File marks for the Explorer: one ASCII character, coloured by type.

The marks and their modes are TurboFrame's (``turboframe.ui.icons``): plain
ASCII, the same width in every terminal, in the blank cell files already have
where folders show their ► ▼; the plain style (the default) leaves that cell
blank. Turbodoo adds the files of an Odoo addon: XML views and data, CSV access
rights, PO translations, the manifest, and the configuration files around them.
"""

from __future__ import annotations

from turboframe.ui.icons import BY_EXTENSION, BY_NAME, FILE, MARKS, MODES, PLAIN, mark_for

__all__ = ["BY_EXTENSION", "BY_NAME", "FILE", "MARKS", "MODES", "PLAIN", "mark_for"]

BY_EXTENSION.update({
    ".xml": ("<", "lightcyan"),  # views, data, QWeb
    ".csv": (",", "lightgreen"),  # ir.model.access.csv, data
    ".po": ("\"", "lightmagenta"),  # translations
    ".pot": ("\"", "magenta"),
    ".scss": ("*", "lightblue"),
    ".rst": ("#", "white"),
    ".cfg": ("=", "lightgray"),
    ".conf": ("=", "lightgray"),
    ".toml": ("=", "lightgray"),
    ".yml": (":", "lightgray"),
    ".yaml": (":", "lightgray"),
})
BY_NAME.update({
    "__manifest__.py": ("&", "lightred"),  # the addon's manifest
    "__init__.py": ("+", "darkgray"),
    "requirements.txt": ("=", "brown"),
})
