# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/app.py (lines 14-35), 6e85a4ea1a4550a65630b1360732d496308c192d;
# changes: moved into a function applied when the TUI starts (never at import), made idempotent,
# reports whether it applied, comments rewritten; ESC followed by a digit is Alt+digit too.
"""Terminal compatibility fixes for Textual's key parser.

Alt+letter must open a menu or reach a dialog's control. A terminal sends it as
ESC followed by the letter, and Textual's parser (``textual._xterm_parser``)
does two things with that which break the Turbo Vision model:

- ``ESC f`` and ``ESC b`` are in its table of sequences as iTerm's word moves
  (Ctrl+Right, Ctrl+Left), so Alt+F and Alt+B never arrive as Alt keys;
- ``ESC 0`` to ``ESC 9`` are in it as the characters macOS types with Option
  and a digit (``ESC 4`` is ``¢``), so Alt+1..9 never select a window;
- every Alt+letter key carries its letter as a character, so the focused input
  line types it before the menus see it.

These are **private Textual APIs**. The fix is applied only by the TUI, when it
starts, so the CLI and the core never touch them; ``tests/test_alt_keys.py``
fails if a Textual upgrade makes it stop working.
"""

from __future__ import annotations

from textual import events

_applied = False


def fix_alt_keys() -> bool:
    """Make Alt+letter arrive as ``alt+<letter>`` with no character. Returns True when applied now."""
    global _applied
    if _applied:
        return False
    from textual._ansi_sequences import ANSI_SEQUENCES_KEYS
    from textual._xterm_parser import XTermParser

    for sequence in ("\x1bf", "\x1bb", *(f"\x1b{digit}" for digit in "0123456789")):
        ANSI_SEQUENCES_KEYS.pop(sequence, None)
    original = XTermParser._sequence_to_key_events

    def alt_keys_type_nothing(self, sequence: str, alt: bool = False):
        for event in original(self, sequence, alt):
            if event.key.startswith("alt+") and len(event.key) == 5:
                event = events.Key(event.key, None)
            yield event

    XTermParser._sequence_to_key_events = alt_keys_type_nothing
    _applied = True
    return True
