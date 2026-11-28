# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/editor/search.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: find only (no replace yet); messages without Divide's i18n; no origin or prompt options.
"""Find over plain text, independent of the interface.

Offsets are code-point indexes into the text. The options follow Turbo
Pascal's Find dialog: case sensitive, whole words only, regular expression and
direction. A search that reaches the end wraps around to the start.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class SearchOptions:
    case_sensitive: bool = False
    whole_words: bool = False
    regex: bool = False
    backward: bool = False


class SearchError(ValueError):
    """The search text is not a valid pattern."""


def compile_pattern(query: str, opts: SearchOptions) -> re.Pattern[str]:
    if not query:
        raise SearchError("Empty search text")
    body = query if opts.regex else re.escape(query)
    if opts.whole_words:
        body = rf"(?<!\w)(?:{body})(?!\w)"
    flags = re.MULTILINE | (0 if opts.case_sensitive else re.IGNORECASE)
    try:
        return re.compile(body, flags)
    except re.error as exc:
        raise SearchError(f"Bad regular expression: {exc}") from exc


def find(text: str, pattern: re.Pattern[str], pos: int, *, backward: bool = False) -> re.Match[str] | None:
    """First match at/after ``pos``, or the last one ending at/before ``pos`` when backward.

    Empty matches are skipped so that repeated searches always move.
    """
    if backward:
        last = None
        for m in pattern.finditer(text, 0, pos):
            if m.end() > m.start():
                last = m
        return last
    while pos <= len(text):
        m = pattern.search(text, pos)
        if m is None:
            return None
        if m.end() > m.start():
            return m
        pos = m.start() + 1
    return None


def find_wrapping(text: str, pattern: re.Pattern[str], pos: int, *, backward: bool = False) -> tuple[re.Match[str] | None, bool]:
    """``find``, then from the other end of the text: (the match, whether it wrapped)."""
    found = find(text, pattern, pos, backward=backward)
    if found is not None:
        return found, False
    found = find(text, pattern, len(text) if backward else 0, backward=backward)
    return found, found is not None
