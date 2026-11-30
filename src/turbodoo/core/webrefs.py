# SPDX-License-Identifier: GPL-3.0-or-later
"""What a name in an addon's XML, JavaScript or manifest refers to, read from the text alone.

``reference_at(name, text, offset)`` is what Go to definition asks first, for a
file the Python language server does not know (and for a manifest's file
lists): the reference under the cursor, if there is one.

* XML: an XML id (``inherit_id="web.layout"``, ``ref="base.group_user"``,
  ``parent=``, ``action=``, ``groups="a,b"``, ``ref('x')`` inside ``eval``) or
  a QWeb template's name (``t-call``, ``t-inherit``).
* JavaScript: the template of an OWL component (``static template = "x"``).
* ``__manifest__.py``: an entry of ``data`` / ``demo`` (a file of the module),
  or of ``assets`` (``module/static/...``, maybe a glob; ``("include",
  "bundle")`` names a bundle, not a file).

``declarations(text)`` lists what an XML file declares (the ids of its
records, templates and menus; its QWeb ``t-name``) with their places, so a
reference can be found. Nothing here reads a file; the service does.
"""

from __future__ import annotations

import ast
import bisect
import re
from dataclasses import dataclass
from xml.parsers import expat

XMLID_ATTRIBUTES = {"inherit_id", "ref", "parent", "action", "groups", "model_id", "group_id"}
QWEB_ATTRIBUTES = {"t-call", "t-inherit"}
DECLARING_TAGS = {"record", "template", "menuitem", "act_window", "report"}
MANIFEST_FILES = ("data", "demo", "qweb")
ASSET_DIRECTIVES = {"include", "remove", "prepend", "append", "before", "after", "replace"}
_XMLID = re.compile(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?\Z")
_QWEB_NAME = re.compile(r"[A-Za-z0-9_][\w.\-]*\Z")
_ATTRIBUTE = re.compile(r"([\w:.-]+)\s*=\s*(\"([^\"]*)\"|'([^']*)')")
_REF_CALL = re.compile(r"\bref\(\s*([\"'])([^\"']*)\1\s*\)")
_TEMPLATE_JS = re.compile(r"\btemplate\s*[=:]\s*([\"'`])")


@dataclass(frozen=True)
class Reference:
    kind: str   # xmlid, qweb, data (a file of the module), asset (a path or glob from the addons), bundle, dynamic
    value: str
    start: int  # the value's place in the text (offsets)
    end: int


@dataclass(frozen=True)
class Declaration:
    kind: str   # xmlid (a record's, template's or menu's id) or qweb (a t-name)
    name: str   # as written: "view_form", "base.view_form", "web.Layout"
    row: int    # 0-based, where the name is
    column: int  # in characters
    tag: str    # the element that declares it


def split_xmlid(value: str, module: str | None) -> tuple[str, str] | None:
    """``module.name`` -> (module, name); a bare ``name`` belongs to ``module`` (the file's own)."""
    if "." in value:
        head, _, tail = value.partition(".")
        return head, tail
    return (module, value) if module else None


# ---------------------------------------------------------------- under the cursor
def reference_at(name: str, text: str, offset: int) -> Reference | None:
    """The reference under ``offset`` in ``text`` (a file called ``name``), or None."""
    lower = name.lower()
    if lower in ("__manifest__.py", "__openerp__.py"):
        return manifest_reference_at(text, offset)
    if lower.endswith(".xml") or lower.endswith(".html"):
        return xml_reference_at(text, offset)
    if lower.endswith(".js") or lower.endswith(".mjs"):
        return js_reference_at(text, offset)
    return None


def _in_comment(text: str, offset: int) -> bool:
    opened = text.rfind("<!--", 0, offset)
    return opened >= 0 and text.rfind("-->", opened, offset) < 0


def xml_reference_at(text: str, offset: int) -> Reference | None:
    """An attribute's value under ``offset`` that names an XML id or a QWeb template."""
    if _in_comment(text, offset):
        return None
    start = text.rfind("<", 0, offset + 1)
    if start < 0 or text.rfind(">", start, offset) >= 0:
        return None  # not inside a tag
    end = text.find(">", start)
    end = len(text) if end < 0 else end
    for match in _ATTRIBUTE.finditer(text, start, end):
        group = 3 if match.group(3) is not None else 4
        a, b = match.start(group), match.end(group)
        if not a <= offset <= b:
            continue
        attribute, value = match.group(1), match.group(group)
        if attribute in QWEB_ATTRIBUTES:
            kind = "qweb" if _QWEB_NAME.match(value) else "dynamic"
            return Reference(kind, value, a, b)
        if attribute in XMLID_ATTRIBUTES:
            # groups="base.group_user,!base.group_portal": the one under the cursor
            for part in re.finditer(r"[^,\s!]+", value):
                if part.start() <= offset - a <= part.end():
                    kind = "xmlid" if _XMLID.match(part.group(0)) else "dynamic"
                    return Reference(kind, part.group(0), a + part.start(), a + part.end())
            return None
        for call in _REF_CALL.finditer(value):  # eval="[(4, ref('base.group_user'))]"
            if call.start(2) <= offset - a <= call.end(2):
                kind = "xmlid" if _XMLID.match(call.group(2)) else "dynamic"
                return Reference(kind, call.group(2), a + call.start(2), a + call.end(2))
        return None
    return None


def js_reference_at(text: str, offset: int) -> Reference | None:
    """``static template = "module.Name"`` (or ``template: "..."``): the QWeb template under ``offset``."""
    line_start = text.rfind("\n", 0, offset) + 1
    line_end = text.find("\n", offset)
    line_end = len(text) if line_end < 0 else line_end
    for match in _TEMPLATE_JS.finditer(text, line_start, line_end):
        quote = match.group(1)
        close = text.find(quote, match.end(), line_end)
        if close < 0 or not match.end() <= offset <= close:
            continue
        value = text[match.end(): close]
        kind = "qweb" if _QWEB_NAME.match(value) else "dynamic"
        return Reference(kind, value, match.end(), close)
    return None


class _Offsets:
    """``ast``'s (line, byte column) as offsets into the text."""

    def __init__(self, text: str) -> None:
        self.lines = text.splitlines(keepends=True)
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line))

    def offset(self, lineno: int, byte_col: int) -> int:
        line = self.lines[lineno - 1] if 0 < lineno <= len(self.lines) else ""
        column = len(line.encode("utf-8")[:byte_col].decode("utf-8", "replace")) if not line.isascii() else byte_col
        return self.starts[min(lineno - 1, len(self.starts) - 1)] + column


def manifest_reference_at(text: str, offset: int) -> Reference | None:
    """The ``data`` / ``demo`` / ``assets`` entry under ``offset`` in a manifest (read with ``ast``, never run)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    manifest = next((n.value for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Dict)), None)
    if manifest is None:
        return None
    places = _Offsets(text)

    def string_at(node: ast.AST) -> tuple[str, int, int] | None:
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)) or node.end_lineno is None:
            return None
        a = places.offset(node.lineno, node.col_offset)
        b = places.offset(node.end_lineno, node.end_col_offset or 0)
        if not a <= offset <= b:
            return None
        quote = 1 if text[a: a + 1] in "\"'" else 0
        return node.value, a + quote, b - quote

    for key, value in zip(manifest.keys, manifest.values):
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            continue
        if key.value in MANIFEST_FILES and isinstance(value, (ast.List, ast.Tuple)):
            for item in value.elts:
                found = string_at(item)
                if found is not None:
                    return Reference("data", *found)
        elif key.value == "assets" and isinstance(value, ast.Dict):
            for entries in value.values:
                if not isinstance(entries, (ast.List, ast.Tuple)):
                    continue
                for item in entries.elts:
                    found = string_at(item)
                    if found is not None:
                        return Reference("asset", *found)
                    if isinstance(item, (ast.List, ast.Tuple)) and item.elts:
                        directive = item.elts[0].value if isinstance(item.elts[0], ast.Constant) else None
                        for index, part in enumerate(item.elts[1:], start=1):
                            found = string_at(part)
                            if found is None:
                                continue
                            if directive == "include" or (index == 1 and directive in ASSET_DIRECTIVES
                                                          and "/" not in found[0]):
                                return Reference("bundle", *found)
                            return Reference("asset", *found)
                        if string_at(item.elts[0]) is not None:
                            return None  # on the directive itself
    return None


def asset_parts(value: str) -> tuple[str, str] | None:
    """``module/static/src/**/*.js`` -> (module, ``static/src/**/*.js``); None for a path without a module."""
    parts = value.strip().lstrip("/").split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1]


def is_glob(path: str) -> bool:
    return any(c in path for c in "*?[")


# ---------------------------------------------------------------- what a file declares
def declarations(text: str) -> list[Declaration]:
    """The XML ids and QWeb names ``text`` declares, with their places; what precedes a syntax error counts."""
    found: list[Declaration] = []
    lines = text.splitlines()
    parser = expat.ParserCreate()
    line_starts = [0]
    for line in text.splitlines(keepends=True):
        line_starts.append(line_starts[-1] + len(line))

    def place(attribute: str) -> tuple[int, int]:
        row, byte_col = parser.CurrentLineNumber - 1, parser.CurrentColumnNumber
        line = lines[row] if 0 <= row < len(lines) else ""
        column = byte_col if line.isascii() else len(line.encode("utf-8")[:byte_col].decode("utf-8", "replace"))
        start = line_starts[min(row, len(line_starts) - 1)] + column
        end = text.find(">", start)
        match = re.compile(rf"\b{re.escape(attribute)}\s*=\s*[\"']").search(text, start, end if end > 0 else None)
        if match is None:
            return row, column
        at = match.end()
        row = bisect.bisect_right(line_starts, at) - 1
        return row, at - line_starts[row]

    def start(tag: str, attrs: dict[str, str]) -> None:
        if tag in DECLARING_TAGS and attrs.get("id"):
            found.append(Declaration("xmlid", attrs["id"], *place("id"), tag))
        if attrs.get("t-name"):
            found.append(Declaration("qweb", attrs["t-name"], *place("t-name"), tag))

    parser.StartElementHandler = start
    try:
        parser.Parse(text, True)
    except (expat.ExpatError, ValueError, RecursionError):
        pass
    return found


def matches(declaration: Declaration, reference: Reference, target_module: str, name: str,
            declaring_module: str) -> bool:
    """Whether ``declaration`` (in a file of ``declaring_module``) is what ``reference`` names: ``name`` of
    ``target_module`` (as split_xmlid gave them)."""
    full = (declaration.name if "." in declaration.name else f"{declaring_module}.{declaration.name}")
    wanted = f"{target_module}.{name}"
    if reference.kind == "xmlid":
        return declaration.kind == "xmlid" and full == wanted
    if reference.kind == "qweb":
        if declaration.kind == "xmlid":  # <template id="x"> (or a view record) is called as module.x
            return declaration.tag in ("template", "record") and full == wanted
        # a t-name is a name of its own: "web.Layout" (Odoo 17 on), or a bare one in the module's files
        return declaration.name == reference.value or (
            "." not in declaration.name and declaring_module == target_module and declaration.name == name)
    return False
