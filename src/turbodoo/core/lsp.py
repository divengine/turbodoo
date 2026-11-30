# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/lsp/__init__.py (line_starts, to_position, to_offset, _bisect,
# from_snippet, plain_markup) and src/divide/ui/lsp.py (clean_hover), ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: no server table here (turbodoo.services.lsp has it); clean_hover keeps Python's code and drops
# Markdown's horizontal rules and escapes.
"""What the Language Server Protocol counts, as the editor counts it.

The protocol places a position by line and column in UTF-16 code units; the
editor by character offset in its text. Completions may come as snippets
(``${1:name}``) and hovers as Markdown: both become plain text here.
"""

from __future__ import annotations

import re


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def line_starts(text: str) -> list[int]:
    starts = [0]
    for m in re.finditer("\n", text):
        starts.append(m.end())
    return starts


def to_position(text: str, offset: int, starts: list[int] | None = None) -> tuple[int, int]:
    """Text offset -> (line, UTF-16 column)."""
    starts = starts or line_starts(text)
    offset = max(0, min(offset, len(text)))
    line = max(0, _bisect(starts, offset))
    return line, _utf16_len(text[starts[line]:offset])


def to_offset(text: str, line: int, character: int, starts: list[int] | None = None) -> int:
    """(line, UTF-16 column) -> text offset (clamped to the line)."""
    starts = starts or line_starts(text)
    if line >= len(starts):
        return len(text)
    begin = starts[line]
    end = starts[line + 1] - 1 if line + 1 < len(starts) else len(text)
    units = 0
    for i, ch in enumerate(text[begin:end]):
        if units >= character:
            return begin + i
        units += 2 if ord(ch) > 0xFFFF else 1
    return end


def _bisect(starts: list[int], offset: int) -> int:
    lo, hi = 0, len(starts)
    while lo < hi:
        mid = (lo + hi) // 2
        if starts[mid] <= offset:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1


_SNIPPET = re.compile(r"\\([$}\\])|\$\{(\d+)(?::((?:[^{}\\]|\\.)*))?\}|\$\{(\d+)\|([^|]*)\|\}|\$(\d+)")


def from_snippet(text: str, caret: str) -> str:
    """A snippet as plain text: placeholders keep their default text, the first
    tab stop (or $0) becomes ``caret``."""
    placed = False

    def repl(m: re.Match) -> str:
        nonlocal placed
        if m.group(1):
            return m.group(1)
        if m.group(2) is not None:  # ${1:default}
            default = from_snippet(m.group(3) or "", caret="") if m.group(3) else ""
            if not default and not placed:
                placed = True
                return caret
            return default
        if m.group(4) is not None:  # ${1|a,b|}
            return m.group(5).split(",")[0]
        if not placed:  # $1, $0
            placed = True
            return caret
        return ""

    return _SNIPPET.sub(repl, text)


def plain_markup(value) -> str:
    """Hover contents (MarkupContent, MarkedString or a list) as text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "\n\n".join(plain_markup(v) for v in value if v)
    text = getattr(value, "value", None)
    return text if isinstance(text, str) else str(value)


def clean_hover(text: str) -> str:
    """Markdown's fences, heading marks, rules and escapes out of a hover; blank runs squeezed."""
    text = re.sub(r"```\w*\n?", "", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^\s*(?:-{3,}|\*{3,}|_{3,})\s*$", "", text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|<>])", r"\1", text)
    text = text.replace("&nbsp;", " ")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
