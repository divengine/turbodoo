# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/icons.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: the marks of an Odoo addon's files (Python, XML views, CSV access rights, PO translations,
# the manifest) instead of Div's and PHP's; no template-language lookup.
"""File marks for the Explorer: one ASCII character, coloured by type.

A Turbo Vision screen is a grid of cells: a character the terminal draws two
cells wide shifts the rest of its line and breaks the frames. So every mark is
plain ASCII, the same width in every terminal, font and platform, and it goes
in the blank cell files already have where folders show their ► ▼: the tree
keeps its width. Options > File type marks turns them on; the plain style
(the default) leaves that cell blank.
"""

from __future__ import annotations

from pathlib import Path

from turbodoo.tui import themes

PLAIN = "plain"
MARKS = "marks"
MODES = (PLAIN, MARKS)

FILE = ("-", "lightgray")  # a file of no known type

# by extension: (mark, colour slot) - a hint of the language where there is one
BY_EXTENSION: dict[str, tuple[str, str]] = {
    ".py": ("@", "yellow"),  # a decorator
    ".xml": ("<", "lightcyan"),  # views, data, QWeb
    ".csv": (",", "lightgreen"),  # ir.model.access.csv, data
    ".po": ("\"", "lightmagenta"),  # translations
    ".pot": ("\"", "magenta"),
    ".js": (";", "yellow"),
    ".css": ("*", "lightblue"),
    ".scss": ("*", "lightblue"),
    ".json": (":", "yellow"),
    ".md": ("#", "white"),
    ".rst": ("#", "white"),
    ".html": ("<", "lightred"),
    ".sh": ("$", "lightgreen"),
    ".txt": ("=", "lightgray"),
    ".cfg": ("=", "lightgray"),
    ".conf": ("=", "lightgray"),
    ".toml": ("=", "lightgray"),
    ".yml": (":", "lightgray"),
    ".yaml": (":", "lightgray"),
    ".png": ("^", "lightmagenta"),  # a mountain: a picture
    ".jpg": ("^", "lightmagenta"),
    ".gif": ("^", "lightmagenta"),
    ".svg": ("^", "lightmagenta"),
}
BY_NAME: dict[str, tuple[str, str]] = {
    "__manifest__.py": ("&", "lightred"),  # the addon's manifest
    "__init__.py": ("+", "darkgray"),
    ".gitignore": ("!", "lightred"),
    "LICENSE": ("c", "lightgray"),
    "requirements.txt": ("=", "brown"),
}


def mark_for(path: Path, palette: themes.Palette | None = None) -> tuple[str, str]:
    """``(mark, colour)`` of a file; the colour is the slot's ``#RRGGBB`` in the palette."""
    mark, slot = BY_NAME.get(path.name) or BY_EXTENSION.get(path.suffix.lower()) or FILE
    return mark, (palette or themes.current()).hex(slot)
