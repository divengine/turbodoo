# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, tests/test_alt_keys.py, 6e85a4ea1a4550a65630b1360732d496308c192d;
# changes: the fix is applied explicitly (turboframe.ui.compat.fix_alt_keys) instead of on import;
# tests for idempotence and for plain letters added.
"""Alt+letter reaches the menus as ``alt+<letter>`` with no character, Alt+F and Alt+B too.

These tests feed raw escape sequences to Textual's parser, as a real terminal
sends them: Pilot sends key names and would not see the problem.
"""

from __future__ import annotations

from textual._xterm_parser import XTermParser

from turboframe.ui.compat import fix_alt_keys

fix_alt_keys()


def events(data: str) -> list:
    parser = XTermParser()
    return [e for e in list(parser.feed(data)) + list(parser.feed("")) if hasattr(e, "key")]


def keys(data: str) -> list[str]:
    return [event.key for event in events(data)]


def test_alt_f_and_alt_b_are_alt_keys():
    assert keys("\x1bf") == ["alt+f"]
    assert keys("\x1bb") == ["alt+b"]
    assert keys("\x1bx") == ["alt+x"]


def test_alt_letters_type_nothing():
    """Without a character, no input line types the letter: the menus get it."""
    assert [(e.key, e.character, e.is_printable) for e in events("\x1bh")] == [("alt+h", None, False)]


def test_plain_letters_still_type():
    assert [(e.key, e.character) for e in events("c")] == [("c", "c")]


def test_the_fix_is_applied_once():
    assert fix_alt_keys() is False
    assert keys("\x1bw") == ["alt+w"]


def test_alt_digits_are_alt_keys():
    """Alt+1..9 select windows: ESC 4 is not the cent sign."""
    assert [(e.key, e.character) for e in events("\x1b4")] == [("alt+4", None)]
    assert keys("\x1b1") == ["alt+1"]
