# SPDX-License-Identifier: GPL-3.0-or-later
"""The symbols of an addon's XML, JavaScript and CSS/SCSS files: what the Outline shows for them.

Only the standard library reads the text, and nothing is run:

* XML (``expat``): records with their model and id, views (with the view they
  inherit), actions, menu items (nested as declared), QWeb templates, both
  ``<template id=...>`` and ``<t t-name=...>``. A syntax error keeps the
  symbols read before it and reports the error.
* JavaScript (a scanner that skips comments, strings and regular
  expressions, then counts braces): classes, OWL components (a class that
  ``extends Component``, labelled with its ``static template``), their methods
  and static fields, functions, ``patch(...)`` calls and registry additions
  (``registry.category("actions").add("key", ...)``).
* CSS and SCSS (the same scanner): selectors, nested as written, at-rules
  (``@media``, ``@mixin``...) and variables (``$name`` and ``--name``), at a
  coarse level: declarations are not listed.

The symbols are those of ``turbodoo.core.pysymbols`` (rows 0-based, columns in
characters), so the Outline shows them the same way.
"""

from __future__ import annotations

import bisect
import re
from xml.parsers import expat

from turbodoo.core.pysymbols import Outline, Symbol
from turbodoo.core.pysymbols import outline as python_outline

CONTAINERS = {"odoo", "openerp", "data", "templates"}  # XML elements that only hold the others
ACTION_TAGS = {"act_window", "report"}  # the old shortcuts for actions
SUFFIXES = {".py": "python", ".xml": "xml", ".js": "javascript", ".mjs": "javascript", ".css": "css",
            ".scss": "scss"}
DETAIL_MAX = 60
MAX_TEXT = 1_000_000  # a larger XML, JavaScript or CSS file (a built bundle) gets no outline: it would take seconds


def outline_for(name: str, text: str) -> Outline | None:
    """The outline of ``text`` as a file called ``name``; None for a kind of file without one."""
    kind = SUFFIXES.get(name[name.rfind("."):].lower() if "." in name else "")
    if kind == "python":
        return python_outline(text)
    if kind is not None and len(text) > MAX_TEXT:
        return Outline([], "too large for an outline")
    if kind == "xml":
        return xml_outline(text)
    if kind == "javascript":
        return js_outline(text)
    if kind in ("css", "scss"):
        return css_outline(text, scss=kind == "scss")
    return None


class _Lines:
    """Offsets of a text as (row, column) in characters."""

    def __init__(self, text: str) -> None:
        self.starts = [0] + [m.end() for m in re.finditer(r"\r\n|\r|\n", text)]

    def at(self, offset: int) -> tuple[int, int]:
        row = bisect.bisect_right(self.starts, offset) - 1
        return row, offset - self.starts[row]

    def offset(self, row: int, column: int) -> int:
        return self.starts[min(row, len(self.starts) - 1)] + column


def _short(text: str, limit: int = DETAIL_MAX) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


# ---------------------------------------------------------------- XML
class _XmlReader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = _Lines(text)
        self.raw_lines = text.splitlines()
        self.symbols: list[Symbol] = []
        self.stack: list[tuple[str, Symbol | None]] = []  # (tag, the symbol it opened)
        self.fields: list[tuple[str, list[str]]] = []  # the <field> being read: its name, its text
        self.values: dict[int, dict[str, str]] = {}  # id(record symbol) -> its fields
        self.parser = expat.ParserCreate()
        self.parser.StartElementHandler = self.start
        self.parser.EndElementHandler = self.end
        self.parser.CharacterDataHandler = self.data

    def row_column(self) -> tuple[int, int]:
        """Where the element now read starts (expat counts the columns of a line in bytes)."""
        row, byte_col = self.parser.CurrentLineNumber - 1, self.parser.CurrentColumnNumber
        line = self.raw_lines[row] if 0 <= row < len(self.raw_lines) else ""
        return row, (byte_col if line.isascii() else len(line.encode("utf-8")[:byte_col].decode("utf-8", "replace")))

    def name_place(self, row: int, column: int, attribute: str, value: str) -> tuple[int, int]:
        """The (row, column) of ``attribute``'s value in the tag that starts at (row, column)."""
        start = self.lines.offset(row, column)
        end = self.text.find(">", start)
        found = re.compile(rf"\b{re.escape(attribute)}\s*=\s*([\"'])").search(self.text, start, end if end > 0 else None)
        return self.lines.at(found.end()) if found else (row, column)

    def parent(self) -> Symbol | None:
        return next((s for _, s in reversed(self.stack) if s is not None), None)

    def add(self, symbol: Symbol) -> None:
        holder = self.parent()
        (holder.children if holder is not None else self.symbols).append(symbol)

    def start(self, tag: str, attrs: dict[str, str]) -> None:
        row, column = self.row_column()
        symbol: Symbol | None = None
        holder = self.parent()
        if tag == "field" and holder is not None and holder.kind in ("record", "view", "action"):
            self.fields.append((attrs.get("name", ""), []))
            if attrs.get("ref"):
                self.values.setdefault(id(holder), {})[attrs.get("name", "")] = attrs["ref"]
        elif tag == "record" and holder is None:
            model, xmlid = attrs.get("model", ""), attrs.get("id", "")
            kind = ("view" if model == "ir.ui.view" else "action" if model.startswith("ir.actions.")
                    else "menu" if model == "ir.ui.menu" else "record")
            symbol = self._symbol(kind, xmlid or "(no id)", f"[{model}]", row, column, "id", xmlid)
        elif tag == "template" and holder is None:
            xmlid = attrs.get("id", "") or attrs.get("t-name", "")
            symbol = self._symbol("template", xmlid or "(no id)", _inherits(attrs.get("inherit_id")), row, column,
                                  "id" if attrs.get("id") else "t-name", xmlid)
        elif tag == "menuitem" and (holder is None or holder.kind == "menu"):
            detail = f'"{attrs["name"]}"' if attrs.get("name") else ""
            if attrs.get("action"):
                detail = f"{detail} → {attrs['action']}".strip()
            symbol = self._symbol("menu", attrs.get("id", "") or "(no id)", detail, row, column, "id", attrs.get("id"))
        elif tag in ACTION_TAGS and holder is None:
            model = attrs.get("res_model") or attrs.get("model") or ""
            symbol = self._symbol("action", attrs.get("id", "") or "(no id)", f"[{tag}] {model}".strip(), row,
                                  column, "id", attrs.get("id"))
        elif attrs.get("t-name") and holder is None:
            detail = _inherits(attrs.get("t-inherit"))
            if attrs.get("t-inherit-mode") and detail:
                detail = f"{detail[:-1]}, {attrs['t-inherit-mode']})"
            symbol = self._symbol("template", attrs["t-name"], detail, row, column, "t-name", attrs["t-name"])
        if symbol is not None:
            self.add(symbol)
        self.stack.append((tag, symbol))

    def _symbol(self, kind: str, name: str, detail: str, row: int, column: int, attribute: str,
                value: str | None) -> Symbol:
        if value:
            row, column = self.name_place(row, column, attribute, value)
        return Symbol(kind, name, detail, row, column, row)

    def data(self, text: str) -> None:
        if self.fields and self.stack and self.stack[-1][0] == "field":
            self.fields[-1][1].append(text)

    def end(self, tag: str) -> None:
        _, symbol = self.stack.pop() if self.stack else ("", None)
        holder = self.parent()
        if tag == "field" and self.fields and holder is not None and symbol is None:
            name, parts = self.fields.pop()
            value = "".join(parts).strip()
            if value and name and "\n" not in value:
                self.values.setdefault(id(holder), {}).setdefault(name, value)
        if symbol is not None:
            symbol.end_row = max(symbol.row, self.parser.CurrentLineNumber - 1)
            self._finish(symbol)

    def _finish(self, symbol: Symbol) -> None:
        """The details the record's fields give: the view's model and parent, the action's model."""
        values = self.values.pop(id(symbol), {})
        if symbol.kind == "view":
            model = values.get("model", "")
            symbol.detail = (f"[{model}]" if model else "[ir.ui.view]") + _inherits(values.get("inherit_id"))
        elif symbol.kind == "action" and values.get("res_model"):
            symbol.detail = f"{symbol.detail} {values['res_model']}"
        elif symbol.kind == "menu" and values.get("name") and symbol.detail == "[ir.ui.menu]":
            symbol.detail = f'"{values["name"]}"'


def _inherits(parent: str | None) -> str:
    return f" (inherits {parent})" if parent else ""


def xml_outline(text: str) -> Outline:
    """The records, views, actions, menus and templates of an Odoo XML file."""
    reader = _XmlReader(text)
    error = None
    try:
        reader.parser.Parse(text, True)
    except expat.ExpatError as exc:
        error = f"line {exc.lineno}: {expat.ErrorString(exc.code)}"
    except (ValueError, RecursionError) as exc:
        error = str(exc)
    for symbol in reader.symbols:
        symbol.detail = symbol.detail.strip()
        for child in symbol.children:
            child.detail = child.detail.strip()
    return Outline(reader.symbols, error)


# ---------------------------------------------------------------- the scanner of JS and CSS
_REGEX_BEFORE = set("(,=:[!&|?{};+-*%<>~^") | {""}
_REGEX_KEYWORDS = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do",
                   "else", "yield", "await"}


_TOKEN = re.compile(r"(/\*)|(//)|([\"'`])|(/)|([A-Za-z_$][\w$]*)|(\d[\w.]*)|([^\s\w$\"'`/]+)")
_STRING = {q: re.compile(rf"(?:[^{q}\\\n]|\\.)*") for q in "\"'"}
_STRING["`"] = re.compile(r"(?:[^`\\]|\\.)*", re.DOTALL)
_REGEX_BODY = re.compile(r"(?:[^/\\\[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/")
_NOT_BREAK = re.compile(r"[^\r\n]")


def blank(text: str, *, line_comments: bool = True, regexes: bool = True) -> str:
    """``text`` with its comments and the insides of its strings (and regular expressions) made spaces, line
    breaks kept: what is left are the structures, at the same offsets."""
    pieces: list[str] = []
    kept = 0  # text[:kept] is in pieces
    last = ""  # the last token that is not white space (to tell a regular expression from a division)
    last_word = ""  # the word just before, when the last token was a word (``return /x/``)

    def wipe(a: int, b: int) -> None:
        nonlocal kept
        pieces.append(text[kept:a])
        pieces.append(_NOT_BREAK.sub(" ", text[a:b]))
        kept = b

    i, n = 0, len(text)
    search = _TOKEN.search
    while i < n:
        token = search(text, i)
        if token is None:
            break
        i, kind = token.start(), token.lastindex
        if kind == 5:  # a word
            last_word = token.group(5)
            last, i = last_word[-1], token.end()
        elif kind in (6, 7):  # a number, punctuation
            last, last_word, i = text[token.end() - 1], "", token.end()
        elif kind == 1:  # /* ... */
            end = text.find("*/", i + 2)
            end = n if end < 0 else end + 2
            wipe(i, end)
            i = end
        elif kind == 2 and line_comments and (regexes or last != ":"):  # // ...
            end = text.find("\n", i)
            end = n if end < 0 else end
            wipe(i, end)
            i = end
        elif kind == 3:  # a string
            quote = token.group(3)
            body = _STRING[quote].match(text, i + 1)
            end = body.end() if body else i + 1
            wipe(i + 1, end)
            i = end + 1 if end < n and text[end] == quote else end
            last, last_word = quote, ""
        elif regexes and (last in _REGEX_BEFORE or last_word in _REGEX_KEYWORDS):  # /a regular expression/
            body = _REGEX_BODY.match(text, i + 1)
            if body is not None:
                wipe(i + 1, body.end() - 1)
                i = body.end()
            else:
                i += 1
            last, last_word = "/", ""
        else:  # a division (or // that is not a comment, in CSS)
            last, last_word, i = "/", "", token.end()
    pieces.append(text[kept:])
    return "".join(pieces)


class _Depth:
    """The brace depth at an offset (before its character), from the braces' places alone."""

    def __init__(self, clean: str) -> None:
        self.places: list[int] = []
        self.after: list[int] = []  # the depth after each brace
        depth = 0
        for match in re.finditer(r"[{}]", clean):
            depth = depth + 1 if match.group(0) == "{" else max(0, depth - 1)
            self.places.append(match.start())
            self.after.append(depth)

    def __getitem__(self, offset: int) -> int:
        k = bisect.bisect_left(self.places, offset) - 1
        return self.after[k] if k >= 0 else 0


def _braces(clean: str) -> dict[int, int]:
    """Each ``{``'s offset -> its ``}``'s (the end of the text when it is not closed)."""
    pairs: dict[int, int] = {}
    stack: list[int] = []
    for match in re.finditer(r"[{}]", clean):
        if match.group(0) == "{":
            stack.append(match.start())
        elif stack:
            pairs[stack.pop()] = match.start()
    for open_at in stack:
        pairs[open_at] = len(clean)
    return pairs


# ---------------------------------------------------------------- JavaScript
_IDENT = r"[A-Za-z_$][\w$]*"
_CLASS = re.compile(rf"\bclass\s+({_IDENT})(?:\s+extends\s+([\w$.]+(?:\([^{{]*\))?))?\s*{{")
_FUNCTION = re.compile(rf"\b(?:async\s+)?function\s*\*?\s*({_IDENT})\s*\(([^)]*)\)\s*{{")
_ARROW = re.compile(rf"\b(?:const|let|var)\s+({_IDENT})\s*=\s*(?:async\s+)?"
                    rf"(?:function\b\s*\*?\s*(?:{_IDENT})?\s*\(([^)]*)\)|\(([^)]*)\)\s*=>|({_IDENT})\s*=>)")
_REGISTRY = re.compile(r"\bregistry((?:\s*\.\s*category\s*\(\s*([\"'])[^\"']*\2\s*\))+)\s*\.\s*add\s*\(\s*([\"'])")
_CATEGORY = re.compile(r"category\s*\(\s*[\"']")
_PATCH = re.compile(r"\bpatch\s*\(\s*([\w$.]+)\s*,\s*{")
_MEMBER = re.compile(rf"^[ \t]*((?:static\s+)?(?:async\s+)?(?:get\s+|set\s+)?\*?)({_IDENT})\s*\(([^)]*)\)\s*{{",
                     re.MULTILINE)
_STATIC_FIELD = re.compile(rf"^[ \t]*(static\s+({_IDENT}))\s*=\s*", re.MULTILINE)
_NOT_METHODS = {"if", "for", "while", "switch", "catch", "function", "return", "with", "else"}
_DEFINE = re.compile(r"\bodoo\s*\.\s*define\s*\(")


def _string_at(text: str, quote_at: int) -> tuple[str, int]:
    """The string literal whose opening quote is at ``quote_at``: its value and where it starts."""
    quote = text[quote_at]
    end = text.find(quote, quote_at + 1)
    return text[quote_at + 1: end if end > 0 else len(text)], quote_at + 1


def _signature(params: str) -> str:
    return "(" + ", ".join(p.strip() for p in params.split(",") if p.strip()) + ")"


def js_outline(text: str) -> Outline:
    """Classes, OWL components, functions, patches and registry additions of a JavaScript file."""
    clean = blank(text)
    lines = _Lines(text)
    pairs = _braces(clean)
    depth = _Depth(clean)
    # the bodies of ``odoo.define(..., function (require) {...})`` count as the top level
    top = {0}
    for found in _DEFINE.finditer(clean):
        brace = clean.find("{", found.end())
        if brace >= 0:
            top.add(depth[brace] + 1)
    taken: list[tuple[int, int]] = []  # the class bodies: what is in them is theirs

    def inside_class(offset: int) -> bool:
        return any(a < offset < b for a, b in taken)

    found: list[tuple[int, Symbol]] = []
    for match in _CLASS.finditer(clean):
        brace = match.end() - 1
        if depth[match.start()] not in top and not _assigned(clean, match.start()):
            continue
        name, base = match.group(1), (match.group(2) or "").strip()
        end = pairs.get(brace, len(clean))
        taken.append((brace, end))
        row, column = lines.at(match.start(1))
        members, template = _members(text, clean, brace, end, depth, lines, pairs)
        is_component = base.rsplit(".", 1)[-1] == "Component"
        if is_component:
            detail = f"[{template}]" if template else "(component)"
        else:
            detail = f"(extends {base})" if base else ""
        found.append((match.start(), Symbol("component" if is_component else "class", name, detail, row, column,
                                            lines.at(end)[0], members)))
    for match in _FUNCTION.finditer(clean):
        if depth[match.start()] in top and not inside_class(match.start()):
            brace = match.end() - 1
            row, column = lines.at(match.start(1))
            found.append((match.start(), Symbol("function", match.group(1), _signature(match.group(2)), row, column,
                                                lines.at(pairs.get(brace, len(clean)))[0])))
    for match in _ARROW.finditer(clean):
        if depth[match.start()] in top and not inside_class(match.start()):
            params = next((g for g in match.groups()[1:] if g is not None), "")
            row, column = lines.at(match.start(1))
            brace = clean.find("{", match.end())
            newline = clean.find("\n", match.end())
            end_row = lines.at(pairs[brace])[0] if brace >= 0 and (newline < 0 or brace < newline) else row
            found.append((match.start(), Symbol("function", match.group(1), _signature(params), row, column,
                                                end_row)))
    for match in _PATCH.finditer(clean):
        if inside_class(match.start()):
            continue
        brace = match.end() - 1
        end = pairs.get(brace, len(clean))
        row, column = lines.at(match.start(1))
        members, _ = _members(text, clean, brace, end, depth, lines, pairs)
        found.append((match.start(), Symbol("patch", match.group(1), "", row, column, lines.at(end)[0], members)))
    for match in _REGISTRY.finditer(clean):
        categories = [_string_at(text, m.end() - 1)[0] for m in _CATEGORY.finditer(clean, match.start(1), match.end(1))]
        key, at = _string_at(text, match.end() - 1)
        row, column = lines.at(at)
        found.append((match.start(), Symbol("registry", key, f"[{'.'.join(categories)}]", row, column, row)))
    found.sort(key=lambda pair: pair[0])
    return Outline([symbol for _, symbol in found])


def _assigned(clean: str, offset: int) -> bool:
    """``export const X = class extends ...`` and friends: a class expression given a name at the top level."""
    return bool(re.search(r"=\s*$", clean[max(0, offset - 40): offset]))


def _members(text: str, clean: str, brace: int, end: int, depth: _Depth, lines: _Lines, pairs: dict[int, int]
             ) -> tuple[list[Symbol], str | None]:
    """The methods and static fields right inside the body [brace, end); and the ``static template``."""
    level = depth[brace] + 1
    members: list[tuple[int, Symbol]] = []
    template = None
    for match in _MEMBER.finditer(clean, brace + 1, end):
        name = match.group(2)
        if depth[match.start(2)] != level or name in _NOT_METHODS:
            continue
        body = clean.find("{", match.end() - 1)
        row, column = lines.at(match.start(2))
        prefix = " ".join(match.group(1).split())
        detail = _signature(match.group(3)) + (f" {prefix}" if prefix else "")
        members.append((match.start(), Symbol("method", name, detail, row, column,
                                              lines.at(pairs.get(body, len(clean)))[0])))
    for match in _STATIC_FIELD.finditer(clean, brace + 1, end):
        name = match.group(2)
        if depth[match.start(1)] != level:
            continue
        value_at = match.end()
        row, column = lines.at(match.start(1))
        if text[value_at: value_at + 1] in "\"'`":
            value, _ = _string_at(text, value_at)
            shown = repr(value)
            if name == "template":
                template = value
        else:
            stop = re.search(r"[;\n]", clean[value_at:])
            shown = _short(text[value_at: value_at + (stop.start() if stop else 40)], 40)
        members.append((match.start(), Symbol("attribute", " ".join(match.group(1).split()), shown, row, column, row)))
    members.sort(key=lambda pair: pair[0])
    return [symbol for _, symbol in members], template


# ---------------------------------------------------------------- CSS and SCSS
_VARIABLE = re.compile(r"^\s*(\$[\w-]+|--[\w-]+)\s*:")
_AT_RULE = re.compile(r"^@([\w-]+)\s*(.*)$", re.DOTALL)
_CSS_STRUCTURE = re.compile(r"#\{|[{};]")


def css_outline(text: str, *, scss: bool = False) -> Outline:
    """Selectors (nested), at-rules and variables of a stylesheet; declarations are left out."""
    clean = blank(text, line_comments=scss, regexes=False)
    lines = _Lines(text)
    symbols: list[Symbol] = []
    stack: list[Symbol | None] = []  # per open brace: the symbol it opened (None: one not shown)
    start = 0  # where the statement being read began

    def holder() -> list[Symbol]:
        parent = next((s for s in reversed(stack) if s is not None), None)
        return parent.children if parent is not None else symbols

    i, n = 0, len(clean)
    while i < n:
        found = _CSS_STRUCTURE.search(clean, i)
        if found is None:
            break
        i, c = found.start(), found.group(0)
        if c == "#{":  # SCSS's interpolation: part of the statement
            close = clean.find("}", i)
            i = n if close < 0 else close + 1
            continue
        if c == "{":
            prelude = clean[start:i]
            stripped = prelude.strip()
            symbol = None
            if stripped:
                first = start + (len(prelude) - len(prelude.lstrip()))
                row, column = lines.at(first)
                shown = _short(text[first: first + len(stripped)])
                at_rule = _AT_RULE.match(stripped)
                if at_rule is not None:
                    keyword, rest = at_rule.groups()
                    kind = "mixin" if keyword == "mixin" else "function" if keyword == "function" else "at-rule"
                    if kind == "at-rule":
                        symbol = Symbol(kind, f"@{keyword}", _short(rest), row, column, row)
                    else:
                        name = rest.split("(")[0].strip()
                        name_row, name_column = lines.at(first + stripped.find(name, len(keyword) + 1))
                        symbol = Symbol(kind, _short(name) or f"@{keyword}",
                                        _short("(" + rest.split("(", 1)[1]) if "(" in rest else "", name_row,
                                        name_column, row)
                elif not stripped.endswith(":") and not _is_declaration(stripped):
                    symbol = Symbol("selector", shown, "", row, column, row)
                if symbol is not None:
                    holder().append(symbol)
            stack.append(symbol)
            start = i + 1
        elif c == "}":
            if stack:
                symbol = stack.pop()
                if symbol is not None:
                    symbol.end_row = lines.at(i)[0]
            start = i + 1
        elif c == ";":
            statement = clean[start:i]
            variable = _VARIABLE.match(statement)
            if variable is not None and (scss or variable.group(1).startswith("--")):
                name_at = start + variable.start(1)
                row, column = lines.at(name_at)
                value = text[start + variable.end(): i]
                holder().append(Symbol("variable", variable.group(1), _short(value, 40), row, column,
                                       lines.at(i)[0]))
            start = i + 1
        i += 1
    return Outline(symbols)


def _is_declaration(prelude: str) -> bool:
    """``font: { family: x }`` (SCSS's nested properties) is a declaration, not a selector."""
    return bool(re.match(r"^[\w-]+\s*:\s*$", prelude))


# kind -> one letter, beside pysymbols.ICONS
ICONS = {"record": "R", "view": "V", "action": "X", "menu": "U", "template": "T", "component": "O",
         "registry": "+", "patch": "P", "selector": "S", "variable": "$", "mixin": "@", "at-rule": "@"}
