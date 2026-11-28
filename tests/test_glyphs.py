# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, tests/test_glyphs.py and src/divide/glyphs.py (the CP437 set),
# 6e85a4ea1a4550a65630b1360732d496308c192d;
# changes: the CP437 set kept here as the test's own table; scans Turbodoo's sources; no screen_text,
# since Odoo data is never transliterated (docs/architecture/reuse-study.md, 7.6).
"""Every decorative character Turbodoo draws itself is ASCII or in Turbo Vision's own set (CP437).

A Turbo Vision screen is a grid of cells: a character some terminal or font
draws two cells wide, or not at all, shifts its line and breaks the frames.
This rule is for Turbodoo's **own** strings only. Data (Odoo values, file
names) keeps its Unicode and is never checked or changed by it.
"""

from __future__ import annotations

import ast

from helpers import SRC

# CP437's glyphs: the control range as DOS drew it, then 0x80-0xFF
CP437 = frozenset("☺☻♥♦♣♠•◘○◙♂♀♪♫☼►◄↕‼¶§▬↨↑↓→←∟↔▲▼⌂") | frozenset(bytes(range(128, 256)).decode("cp437"))


def drawn_strings(tree: ast.AST):
    """String constants, but not docstrings."""
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            yield node


def test_only_ascii_and_cp437_glyphs_in_turbodoos_own_strings():
    found = []
    for path in sorted(SRC.rglob("*.py")):
        for node in drawn_strings(ast.parse(path.read_text(encoding="utf-8"), str(path))):
            for ch in node.value:
                if ord(ch) > 127 and ch not in CP437:
                    found.append(f"{path.relative_to(SRC)}:{node.lineno} {ch!r} U+{ord(ch):04X}")
    assert not found, "\n".join(found)


def test_the_table_is_cp437():
    assert {"░", "▒", "▓", "█", "─", "│", "═", "║", "►", "◄", "↑", "↓"} <= CP437
    assert not {"…", "—", "✓", "株", "é"} & (CP437 - frozenset(bytes(range(128, 256)).decode("cp437")))
