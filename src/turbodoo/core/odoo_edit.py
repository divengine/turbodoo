# SPDX-License-Identifier: GPL-3.0-or-later
"""Add a model or fields to an existing Odoo module, as minimal text edits of its files.

Everything here works on texts (``files``: a module's files, path relative to the module -> exact text) and
returns a ``Plan``: per file, the text before (``None`` for a new file) and after, plus notes about what was
deliberately left alone. Nothing touches the disk (``turbodoo.services.rad`` reads and writes).

The edits are small and located, never a rewrite of handwritten code:

- ``models/__init__.py`` / ``__init__.py``: one ``from . import x`` line appended, unless ``ast`` finds it.
- the access CSV: a row appended under the file's own header (Odoo 19 ``security/ir.model.access.csv``,
  Odoo 20 ``security/ir.access.csv``), unless a row with that id is there.
- ``__manifest__.py``: an entry inserted into the ``data`` list next to the entries of its kind, located by
  ``ast``; the result must ``literal_eval`` to the same manifest with only those entries added.
- a model class: field lines after its last field, compute methods after its last statement (``ast`` line
  numbers); ``api``/``fields`` added to its ``from odoo import``.
- form and list views: ``<field>`` lines after the last field of the only form (list) view of the model in
  the module, located with expat positions; skipped with a note when there is not exactly one.

When a file cannot be edited this way (a manifest that is not a literal, a ``data`` that is not a list, a
class that is not found), ``EditRefused`` says so and nothing is planned. Every text planned is parsed again
(``validate``: ``ast`` for Python, ElementTree for XML, ``csv`` for CSV, ``literal_eval`` for the manifest).
"""

from __future__ import annotations

import ast
import csv
import difflib
import io
import keyword
import re
import xml.etree.ElementTree as ET
import xml.parsers.expat
from collections.abc import Mapping
from dataclasses import dataclass, field

from turbodoo.core import odoo_scaffold as gen

MANIFEST = "__manifest__.py"
TYPES = ("Char", "Text", "Integer", "Float", "Boolean", "Date", "Datetime", "Selection", "Many2one", "One2many",
         "Many2many")
RELATIONAL = ("Many2one", "One2many", "Many2many")
MODES = ("plain", "related", "computed")
_RESERVED = {"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"}
_IDENT = re.compile(r"[a-z_][a-z0-9_]*\Z")
_PATH = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)*\Z")
_SERIES = re.compile(r"(\d+\.\d+)\.\d+")


class EditRefused(ValueError):
    """The module's files cannot be edited deterministically; the message says why, for the user."""


@dataclass(frozen=True)
class Change:
    path: str  # relative to the module folder, with "/"
    before: str | None = field(repr=False)  # the text as read (None: a new file)
    after: str = field(repr=False)


@dataclass(frozen=True)
class Plan:
    changes: tuple[Change, ...]
    notes: tuple[str, ...] = ()  # what was left alone, and why


@dataclass(frozen=True)
class ModelSpec:
    model: str  # library.book, or the model extended (res.partner)
    inherit: bool = False  # an extension (_inherit) rather than a new model (_name)
    title: str = ""  # a new model's _description (empty: from the name)
    views: bool = True  # list, form and search views, an action and a menu (new models)


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: str  # one of TYPES
    label: str = ""  # string= (empty: Odoo's, from the name)
    comodel: str = ""  # relational fields
    inverse: str = ""  # One2many: the Many2one on the comodel
    selection: tuple[tuple[str, str], ...] = ()
    mode: str = "plain"  # plain, related (``related``) or computed (``depends``)
    related: str = ""
    depends: tuple[str, ...] = ()
    required: bool = False


# ------------------------------------------------------------ reading
def manifest_of(text: str) -> dict:
    """The manifest as Odoo reads it; ``EditRefused`` when it is not a literal dict."""
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError) as exc:
        raise EditRefused(f"{MANIFEST} is not a literal dictionary ({exc.__class__.__name__}): "
                          "it is not edited.") from exc
    if not isinstance(value, dict):
        raise EditRefused(f"{MANIFEST} is not a dictionary: it is not edited.")
    return value


def series_of(manifest_text: str) -> str | None:
    """19.0 or 20.0 from the manifest's version (``19.0.1.0.0``); None when it does not say."""
    try:
        version = str(manifest_of(manifest_text).get("version", ""))
    except EditRefused:
        return None
    match = _SERIES.match(version)
    return match.group(1) if match and match.group(1) in gen.SERIES else None


def declared_models(text: str) -> list[str]:
    """The ``_name`` of every class of a Python file (string constants only), in order."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            value = _class_value(node, "_name")
            if isinstance(value, str) and value not in found:
                found.append(value)
    return found


@dataclass(frozen=True)
class ModelClass:
    path: str
    name: str  # the class
    model: str  # its _name, else its (first) _inherit
    line: int


def model_classes(files: Mapping[str, str]) -> list[ModelClass]:
    """The classes of the module's Python files that declare ``_name`` or ``_inherit``, by path and line."""
    out = []
    for path in sorted(p for p in files if p.endswith(".py")):
        try:
            tree = ast.parse(files[path])
        except (SyntaxError, ValueError):
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                model = _model_of(node)
                if model:
                    out.append(ModelClass(path, node.name, model, node.lineno))
    return out


def _class_value(node: ast.ClassDef, name: str):
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in stmt.targets):
            try:
                return ast.literal_eval(stmt.value)
            except ValueError:
                return None
    return None


def _model_of(node: ast.ClassDef) -> str:
    name = _class_value(node, "_name")
    if isinstance(name, str):
        return name
    inherit = _class_value(node, "_inherit")
    if isinstance(inherit, (list, tuple)) and inherit and isinstance(inherit[0], str):
        return inherit[0]
    return inherit if isinstance(inherit, str) else ""


# ------------------------------------------------------------ checking what is written
def validate(path: str, text: str) -> None:
    """``EditRefused`` unless ``text`` parses as what ``path`` is (Python, the manifest, XML, CSV)."""
    try:
        if path.endswith(".py"):
            ast.parse(text, path)
            if path.rsplit("/", 1)[-1] == MANIFEST:
                manifest_of(text)
        elif path.endswith(".xml"):
            ET.fromstring(text.encode("utf-8"))
        elif path.endswith(".csv"):
            rows = list(csv.reader(io.StringIO(text)))
            if rows and any(len(r) != len(rows[0]) for r in rows[1:] if r):
                raise EditRefused(f"{path}: its rows do not all have the header's columns.")
    except ET.ParseError as exc:  # (a SyntaxError too)
        raise EditRefused(f"{path} would not be valid XML ({exc}): not written.") from exc
    except SyntaxError as exc:
        raise EditRefused(f"{path} would not be valid Python ({exc.msg}, line {exc.lineno}): not written.") from exc
    except csv.Error as exc:
        raise EditRefused(f"{path} would not be valid CSV ({exc}): not written.") from exc


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def _ended(text: str) -> str:
    """``text`` ending with a line break (its own kind), unless it is empty."""
    return text if not text or text.endswith(("\n", "\r")) else text + _newline(text)


def _char_offset(text: str, lineno: int, col: int) -> int:
    """The offset in ``text`` of ``ast``'s (line, UTF-8 byte column)."""
    lines = _lines(text)
    before = sum(len(line) for line in lines[: lineno - 1])
    line = lines[lineno - 1] if lineno - 1 < len(lines) else ""
    return before + len(line.encode("utf-8")[:col].decode("utf-8", "ignore"))


# ------------------------------------------------------------ __init__.py
def add_import(text: str, name: str) -> str:
    """``text`` with ``from . import name`` appended, unless it already imports ``name`` from the package."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise EditRefused(f"An __init__.py is not valid Python (line {exc.lineno}): it is not edited.") from exc
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module is None and any(a.name == name for a in node.names):
                return text
            if node.module == name:
                return text
    return _ended(text) + f"from . import {name}" + _newline(text)


# ------------------------------------------------------------ the manifest's data
def _manifest_dict(text: str) -> ast.Dict:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise EditRefused(f"{MANIFEST} is not valid Python (line {exc.lineno}): it is not edited.") from exc
    exprs = [n for n in tree.body if isinstance(n, ast.Expr)]
    if len(tree.body) != 1 or not exprs or not isinstance(exprs[0].value, ast.Dict):
        raise EditRefused(f"{MANIFEST} is not one dictionary: it is not edited.")
    manifest_of(text)
    return exprs[0].value


def _data_position(entries: list[str], entry: str, series: str) -> int:
    """Where ``entry`` goes in ``data``: after the last entry of its folder; a first access file at the start
    (Odoo 19) or after the views (Odoo 20); other first entries at the end."""
    folder = entry.split("/", 1)[0]
    same = [i for i, e in enumerate(entries) if isinstance(e, str) and e.split("/", 1)[0] == folder]
    if same:
        return same[-1] + 1
    if folder == "security" and series == "19.0":
        return 0
    return len(entries)


def add_data(text: str, new: list[str], series: str) -> str:
    """``text`` with each of ``new`` in the manifest's ``data`` (created when missing), unless already there."""
    manifest = manifest_of(text)
    data = manifest.get("data", [])
    if not isinstance(data, list):
        raise EditRefused(f"The manifest's 'data' is not a list: add {', '.join(new)} to it by hand.")
    wanted = list(data)
    original = text
    for entry in new:
        if entry in wanted:
            continue
        index = _data_position(wanted, entry, series)
        text = _insert_entry(text, entry, index)
        wanted.insert(index, entry)
    if wanted == data and "data" in manifest:
        return original
    try:
        result = manifest_of(text)
    except EditRefused:
        result = None
    if result != {**manifest, "data": wanted}:
        raise EditRefused(f"{MANIFEST} could not be edited exactly: add {', '.join(new)} to its data by hand.")
    return text


def _dict_item(node: ast.Dict, key: str) -> tuple[ast.expr | None, ast.expr | None]:
    """The (key, value) nodes of a written dictionary's ``key`` (its first), or (None, None)."""
    for k, v in zip(node.keys, node.values):
        if isinstance(k, ast.Constant) and k.value == key:
            return k, v
    return None, None


def _insert_entry(text: str, entry: str, index: int) -> str:
    node = _manifest_dict(text)
    key, value = _dict_item(node, "data")
    if key is None:
        return _insert_key(text, node, "data", [entry])
    if not isinstance(value, ast.List):
        raise EditRefused(f"The manifest's 'data' is not a written list: add {entry} to it by hand.")
    return _insert_in_list(text, key, value, entry, index, "'data'")


def _insert_in_list(text: str, key: ast.expr, value: ast.List, entry: str, index: int, what: str) -> str:
    """``text`` with ``entry`` at ``index`` of the written list ``value`` (the value of ``key``): on a line of its
    own when the list has one entry per line, inline otherwise."""
    nl = _newline(text)
    start = _char_offset(text, value.lineno, value.col_offset)
    end = _char_offset(text, value.end_lineno, value.end_col_offset)
    if not value.elts:
        if text[start:end].replace(" ", "").replace("\t", "") != "[]":
            raise EditRefused(f"The manifest's {what} list holds comments only: add {entry} to it by hand.")
        return text[:start] + _render([entry], _indent_at(text, key), nl) + text[end:]
    elts = value.elts
    multiline = all(_starts_line(text, e) for e in elts)
    if index == 0:
        first = elts[0]
        at = _char_offset(text, first.lineno, first.col_offset)
        if multiline:
            line_start = text.rfind("\n", 0, at) + 1
            return text[:line_start] + text[line_start:at] + f"{entry!r},{nl}" + text[line_start:]
        return text[:at] + f"{entry!r}, " + text[at:]
    anchor = elts[index - 1]
    at = _char_offset(text, anchor.end_lineno, anchor.end_col_offset)
    rest = len(text[at:]) - len(text[at:].lstrip(" \t"))
    if text[at + rest: at + rest + 1] == ",":
        at = at + rest + 1
    elif index - 1 == len(elts) - 1:
        if not multiline:  # the last of an inline list: ", entry" before the bracket
            return text[:at] + f", {entry!r}" + text[at:]
        text = text[:at] + "," + text[at:]
        at += 1
    else:
        raise EditRefused(f"The manifest's {what} list cannot be edited exactly: add {entry} to it by hand.")
    if multiline:
        line_end = text.find("\n", at)
        tail = text[at:line_end if line_end >= 0 else len(text)].strip()
        if line_end >= 0 and (not tail or tail.startswith("#")):
            indent = _indent_at(text, anchor)
            return text[:line_end + 1] + f"{indent}{entry!r},{nl}" + text[line_end + 1:]
    return text[:at] + f" {entry!r}," + text[at:]


def _render(value, indent: str, nl: str) -> str:
    """A list or a dictionary of lists as a manifest writes it: one entry per line, ``indent`` being the
    indentation of the line it starts on."""
    inner = indent + "    "
    if isinstance(value, list):
        return "[" + nl + "".join(f"{inner}{_render(v, inner, nl)},{nl}" for v in value) + indent + "]"
    if isinstance(value, dict):
        return "{" + nl + "".join(f"{inner}{k!r}: {_render(v, inner, nl)},{nl}" for k, v in value.items()) \
            + indent + "}"
    return repr(value)


def _starts_line(text: str, node: ast.AST) -> bool:
    at = _char_offset(text, node.lineno, node.col_offset)
    line_start = text.rfind("\n", 0, at) + 1
    return not text[line_start:at].strip()


def _indent_at(text: str, node: ast.AST) -> str:
    at = _char_offset(text, node.lineno, node.col_offset)
    line_start = text.rfind("\n", 0, at) + 1
    prefix = text[line_start:at]
    return prefix if not prefix.strip() else ""


def _insert_key(text: str, node: ast.Dict, key: str, value) -> str:
    """A new ``key: value`` before the dictionary's closing brace: lines of its own when the brace has one,
    inline otherwise."""
    nl = _newline(text)
    if not node.values:
        raise EditRefused(f"{MANIFEST} is an empty dictionary: it is not edited.")
    last = node.values[-1]
    after_last = _char_offset(text, last.end_lineno, last.end_col_offset)
    close = _char_offset(text, node.end_lineno, node.end_col_offset) - 1
    if text[close] != "}":
        raise EditRefused(f"{MANIFEST}: its closing brace was not found where Python puts it.")
    between = text[after_last:close]
    if "," not in between.split("#", 1)[0]:
        text = text[:after_last] + "," + text[after_last:]
        close += 1
    line_start = text.rfind("\n", 0, close) + 1
    if text[line_start:close].strip():
        gap = "" if text[close - 1:close].isspace() else " "
        return text[:close] + f"{gap}{key!r}: {value!r}" + text[close:]
    indent = _indent_at(text, node.keys[-1]) if node.keys[-1] is not None else "    "
    item = f"{key!r}: {_render(value, indent, nl)},"
    return text[:line_start] + indent + item + nl + text[line_start:]


# ------------------------------------------------------------ the manifest's assets
def _asset_pattern(entry: str) -> re.Pattern:
    """An assets entry (a path or a glob, ``**`` for any folders) as a regular expression of paths."""
    out, i = [], 0
    entry = entry.lstrip("/")
    while i < len(entry):
        if entry.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif entry.startswith("**", i):
            out.append(".*")
            i += 2
        elif entry[i] == "*":
            out.append("[^/]*")
            i += 1
        elif entry[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(entry[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def asset_covered(entries: list, path: str) -> str | None:
    """The first plain entry of a bundle's list (a path or a glob) that loads ``path``; None when none does."""
    return next((e for e in entries if isinstance(e, str) and _asset_pattern(e).match(path.lstrip("/"))), None)


def add_assets(text: str, bundle: str, new: list[str]) -> str:
    """``text`` with ``new`` at the end of the manifest's ``assets[bundle]`` (the bundle, or ``assets``, created
    when missing), except the paths an entry already loads. The result must ``literal_eval`` to the same
    manifest with only those paths added."""
    manifest = manifest_of(text)
    if "assets" in manifest and not isinstance(manifest["assets"], dict):
        raise EditRefused("The manifest's 'assets' is not a dictionary: add the files to it by hand.")
    assets = dict(manifest.get("assets", {}))
    current = assets.get(bundle, [])
    if not isinstance(current, list):
        raise EditRefused(f"The manifest's {bundle!r} assets are not a list: add the files to it by hand.")
    wanted = [e for e in dict.fromkeys(new) if asset_covered(current, e) is None]
    if not wanted:
        return text
    nl = _newline(text)
    node = _manifest_dict(text)
    key, value = _dict_item(node, "assets")
    if key is None:
        result = _insert_key(text, node, "assets", {bundle: wanted})
    elif not isinstance(value, ast.Dict):
        raise EditRefused("The manifest's 'assets' is not a written dictionary: add the files to it by hand.")
    else:
        bundle_key, bundle_value = _dict_item(value, bundle)
        if bundle_key is None and not value.keys:
            start = _char_offset(text, value.lineno, value.col_offset)
            end = _char_offset(text, value.end_lineno, value.end_col_offset)
            if text[start:end].replace(" ", "").replace("\t", "") != "{}":
                raise EditRefused("The manifest's 'assets' holds comments only: add the files to it by hand.")
            result = text[:start] + _render({bundle: wanted}, _indent_at(text, key), nl) + text[end:]
        elif bundle_key is None:
            result = _insert_key(text, value, bundle, wanted)
        elif not isinstance(bundle_value, ast.List):
            raise EditRefused(f"The manifest's {bundle!r} assets are not a written list: add the files by hand.")
        else:
            result = text
            for entry in wanted:
                _key, located = _dict_item(_manifest_dict(result), "assets")
                bundle_key, bundle_value = _dict_item(located, bundle)  # type: ignore[arg-type]
                result = _insert_in_list(result, bundle_key, bundle_value, entry,  # type: ignore[arg-type]
                                         len(bundle_value.elts), repr(bundle))  # type: ignore[union-attr]
    try:
        again = manifest_of(result)
    except EditRefused:
        again = None
    if again != {**manifest, "assets": {**assets, bundle: [*current, *wanted]}}:
        raise EditRefused(f"{MANIFEST} could not be edited exactly: add {', '.join(wanted)} to its assets by hand.")
    return result


# ------------------------------------------------------------ access CSV
def add_access_row(text: str | None, model: str, series: str) -> str:
    """The access file with the internal users' row for ``model``; a new file when ``text`` is None. Unchanged
    when a row with that id is there."""
    header, row = gen.access_rows(model, series)
    if text is None:
        return gen._csv([header, row])
    nl = _newline(text)
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return _ended(text) + gen._csv([header, row]).replace("\n", nl)
    have = [c.strip() for c in rows[0]]
    if any(r and r[0].strip() == row[0] for r in rows[1:]):
        return text
    by_name = dict(zip(header, row))
    aliases = {"model_id:id": "model_id/id", "group_id:id": "group_id/id"}
    for a, b in list(aliases.items()):
        aliases[b] = a
    out = []
    for column in have:
        value = by_name.get(column, by_name.get(aliases.get(column, ""), None))
        if value is None and column in ("model_id/id", "model_id:id") and "model_id" in by_name:
            value = f"model_{model.replace('.', '_')}"
        if value is None and column == "model_id" and "model_id:id" in by_name:
            value = model
        if value is None:
            if column in ("id", "model_id", "model_id:id", "model_id/id"):
                raise EditRefused(f"The access file's header ({','.join(have)}) is not the Odoo {series} one: "
                                  "add the row by hand.")
            value = ""
        out.append(value)
    missing = [c for c in ("id", "group_id:id" if series == "19.0" else "group_id/id") if c not in have
               and aliases.get(c) not in have]
    if missing or (series == "19.0" and "perm_read" not in have) or (series == "20.0" and "operation" not in have):
        raise EditRefused(f"The access file's header ({','.join(have)}) is not the Odoo {series} one: "
                          "add the row by hand.")
    line = io.StringIO()
    csv.writer(line, lineterminator=nl).writerow(out)
    return _ended(text) + line.getvalue()


# ------------------------------------------------------------ XML positions
@dataclass
class _Element:
    tag: str
    attrs: dict
    start: int  # character offsets in the text
    end: int = -1
    empty: bool = False  # <tag/>


def _elements(text: str) -> list[_Element]:
    """Every element of an XML text in document order (the order of ElementTree's ``iter()``), with where its
    text starts and ends."""
    data = text.encode("utf-8")
    parser = xml.parsers.expat.ParserCreate()
    found: list[_Element] = []
    stack: list[tuple[_Element, bool]] = []
    content = [False]

    def char(index: int) -> int:
        return len(data[:index].decode("utf-8", "ignore"))

    def start(tag, attrs):
        if stack:
            stack[-1] = (stack[-1][0], True)
        element = _Element(tag, attrs, parser.CurrentByteIndex)
        found.append(element)
        stack.append((element, False))
        content[0] = False

    def end(tag):
        element, children = stack.pop()
        index = parser.CurrentByteIndex
        if not children and not content[0] and data[index - 2:index] == b"/>":
            element.empty, element.end = True, index
        else:
            close = data.find(b">", index)
            element.end = close + 1
        content[0] = True

    def text_seen(_data):
        content[0] = True
        if stack:
            stack[-1] = (stack[-1][0], True)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text_seen
    parser.CommentHandler = text_seen
    try:
        parser.Parse(data, True)
    except xml.parsers.expat.ExpatError as exc:
        raise EditRefused(f"not valid XML ({exc})") from exc
    for element in found:
        element.start, element.end = char(element.start), char(element.end)
    return found


def view_arches(text: str, model: str, kind: str) -> list[ET.Element]:
    """The arch roots of ``model``'s own (not inherited) ``kind`` views (form, or list) in an XML text."""
    return _arches(ET.fromstring(text.encode("utf-8")), model, kind)


def _arches(root: ET.Element, model: str, kind: str) -> list[ET.Element]:
    kinds = ("form",) if kind == "form" else ("list", "tree")
    found = []
    for record in root.iter("record"):
        if record.get("model") != "ir.ui.view":
            continue
        fields_ = {f.get("name"): f for f in record.findall("field")}
        if "inherit_id" in fields_ or fields_.get("model") is None or (fields_["model"].text or "").strip() != model:
            continue
        arch = fields_.get("arch")
        if arch is not None and len(arch) and arch[0].tag in kinds:
            found.append(arch[0])
    return found


def _view_anchor(arch: ET.Element) -> ET.Element | None:
    """The last ``<field>`` of a form's groups (a list's own columns), outside the sub-views of x2many fields."""
    parents = {child: parent for parent in arch.iter() for child in parent}
    best = None
    for element in arch.iter("field"):
        parent = parents.get(element)
        ancestor, nested = parent, False
        while ancestor is not None and ancestor is not arch:
            if ancestor.tag == "field":
                nested = True
            ancestor = parents.get(ancestor)
        if nested:
            continue
        if (arch.tag == "form" and parent is not None and parent.tag == "group") or (
                arch.tag != "form" and parent is arch):
            best = element
    return best


def add_view_fields(text: str, path: str, model: str, kind: str, names: list[tuple[str, str]]) -> tuple[str, str]:
    """``text`` with ``<field>`` lines (``names``: (name, extra attributes)) after the last field of the one
    ``kind`` view (form, or list) of ``model`` in it; and a note when it was left alone ("" otherwise)."""
    label = f"The {kind} view of {model} in {path}"
    root = ET.fromstring(text.encode("utf-8"))
    views = _arches(root, model, kind)
    if len(views) != 1:
        return text, f"{label}: {len(views)} found, not changed."
    arch = views[0]
    present = {f.get("name") for f in arch.iter("field")}
    names = [(n, extra) for n, extra in names if n not in present]
    if not names:
        return text, ""
    anchor = _view_anchor(arch)
    if anchor is None:
        return text, f"{label}: no field to place the new ones after; add them by hand."
    order = list(root.iter())
    elements = _elements(text)
    position = next(i for i, e in enumerate(order) if e is anchor)
    if len(elements) != len(order) or elements[position].tag != "field" or (
            elements[position].attrs.get("name") != anchor.get("name")):
        return text, f"{label}: its elements could not be located; add the fields by hand."
    where = elements[position]
    line_start = text.rfind("\n", 0, where.start) + 1
    line_end = text.find("\n", where.end)
    if text[line_start:where.start].strip() or line_end < 0 or text[where.end:line_end].strip():
        return text, f"{label}: its last field shares a line with other XML; add the fields by hand."
    indent = text[line_start:where.start]
    nl = _newline(text)
    added = "".join(f'{indent}<field name="{n}"{extra}/>{nl}' for n, extra in names)
    return text[:line_end + 1] + added + text[line_end + 1:], ""


def _xml_ids(files: Mapping[str, str]) -> set[str]:
    ids: set[str] = set()
    for path, text in files.items():
        if path.endswith(".xml"):
            try:
                root = ET.fromstring(text.encode("utf-8"))
            except ET.ParseError:
                continue
            ids.update(e.get("id") for e in root.iter() if e.get("id"))
    return ids


def _data_xml(files: Mapping[str, str]) -> list[str]:
    """The XML files the manifest loads, in its order, that are among ``files``."""
    data = manifest_of(files[MANIFEST]).get("data", [])
    if not isinstance(data, list):
        return []
    return [d for d in data if isinstance(d, str) and d.endswith(".xml") and d in files]


def root_menu(files: Mapping[str, str]) -> str | None:
    """The XML id of the module's first top-level menu (a ``<menuitem>`` without parent), in data order."""
    for path in _data_xml(files):
        try:
            root = ET.fromstring(files[path].encode("utf-8"))
        except ET.ParseError:
            continue
        for item in root.iter("menuitem"):
            if not item.get("parent") and item.get("id"):
                return item.get("id")
    return None


# ------------------------------------------------------------ add a model
def model_spec_problem(spec: ModelSpec) -> str | None:
    problem = gen.model_problem(spec.model)
    if problem is None and any(c in spec.title for c in "\r\n\0"):
        problem = "The description is one line."
    return problem


def add_model(files: Mapping[str, str], spec: ModelSpec, series: str) -> Plan:
    """A new model (``_name``) or an extension (``_inherit``) in its own file of ``models/``; for a new model,
    its access row and, when asked, its views, action and menu; the imports and the manifest's data."""
    if MANIFEST not in files:
        raise EditRefused(f"There is no {MANIFEST}: not an Odoo module.")
    if series not in gen.SERIES:
        raise EditRefused(f"Odoo {series} is not one of {', '.join(gen.SERIES)}.")
    problem = model_spec_problem(spec)
    if problem:
        raise EditRefused(problem)
    manifest_of(files[MANIFEST])
    stem = spec.model.replace(".", "_")
    path = f"models/{stem}.py"
    if path in files:
        raise EditRefused(f"{path} already exists: nothing is written over it (Add fields edits it).")
    declared = {m: p for p in sorted(files) if p.endswith(".py") for m in declared_models(files[p])}
    if not spec.inherit and spec.model in declared:
        raise EditRefused(f"{spec.model} is already declared in {declared[spec.model]}.")
    changes: dict[str, tuple[str | None, str]] = {}

    def edit(p: str, after: str) -> None:
        before = files.get(p)
        if after != before:
            changes[p] = (before, after)

    title = spec.title.strip() or " ".join(w.capitalize() for w in re.split(r"[._]", spec.model) if w)
    if spec.inherit:
        edit(path, "from odoo import fields, models\n\n\n"
                   f"class {gen.class_name(spec.model)}(models.Model):\n"
                   f"    _inherit = {spec.model!r}\n")
    else:
        edit(path, gen.model_py(spec.model, title))
    if "models/__init__.py" not in files:
        edit("__init__.py", add_import(files.get("__init__.py", ""), "models"))
    edit("models/__init__.py", add_import(files.get("models/__init__.py", ""), stem))
    data: list[str] = []
    notes: list[str] = []
    if not spec.inherit:
        access = gen.ACCESS_FILE[series]
        edit(access, add_access_row(files.get(access), spec.model, series))
        data.append(access)
        if spec.views:
            views = f"views/{stem}_views.xml"
            if views in files:
                raise EditRefused(f"{views} already exists: nothing is written over it.")
            taken = _xml_ids(files) & {f"view_{stem}_list", f"view_{stem}_form", f"view_{stem}_search",
                                       f"action_{stem}", f"menu_{stem}"}
            if taken:
                raise EditRefused(f"The module already has the XML ids {', '.join(sorted(taken))}.")
            parent = root_menu(files)
            edit(views, gen.views_xml(spec.model, title, parent=parent))
            data.append(views)
            if parent is None:
                notes.append(f"No top-level menu in the module: {title} is a top-level menu of its own.")
    elif spec.views:
        notes.append("An extension gets no views here: inherited views need the original view's id. "
                     "Add fields can add to the module's own views.")
    if data:
        if series != "19.0":
            data.reverse()  # Odoo 20's addons list the access rights after the views
        edit(MANIFEST, add_data(files[MANIFEST], data, series))
    return _plan(changes, notes)


def _plan(changes: dict[str, tuple[str | None, str]], notes: list[str]) -> Plan:
    out = []
    for path in sorted(changes, key=lambda p: (changes[p][0] is None, p)):  # the edits first, then new files
        before, after = changes[path]
        validate(path, after)
        out.append(Change(path, before, after))
    return Plan(tuple(out), tuple(notes))


# ------------------------------------------------------------ add fields
def parse_selection(text: str) -> tuple[tuple[str, str], ...]:
    """``draft:Draft, done:Done`` (or ``draft, done``) as Odoo's (key, label) pairs."""
    pairs = []
    for item in (i.strip() for i in text.split(",")):
        if item:
            key, _sep, label = item.partition(":")
            key = key.strip()
            pairs.append((key, label.strip() or key.replace("_", " ").capitalize()))
    return tuple(pairs)


def parse_paths(text: str) -> tuple[str, ...]:
    """Field names or paths separated by commas or spaces, each once."""
    return tuple(dict.fromkeys(p for p in re.split(r"[\s,]+", text.strip()) if p))


def field_problem(spec: FieldSpec) -> str | None:
    if not _IDENT.match(spec.name) or keyword.iskeyword(spec.name):
        return f"{spec.name!r}: a field name is lowercase letters, digits and _, not starting with a digit."
    if spec.name in _RESERVED or spec.name.startswith("_"):
        return f"{spec.name!r} is a name Odoo keeps for itself."
    if spec.type not in TYPES:
        return f"{spec.type}: not one of {', '.join(TYPES)}."
    if spec.mode not in MODES:
        return f"{spec.mode}: not one of {', '.join(MODES)}."
    if any(c in spec.label for c in "\r\n\0"):
        return "The label is one line."
    if spec.mode == "related":
        if not _PATH.match(spec.related) or "." not in spec.related:
            return f"{spec.name}: a related field names a path of fields (partner_id.name)."
        return None
    if spec.type in RELATIONAL and (problem := gen.model_problem(spec.comodel)):
        return f"{spec.name}: the comodel. {problem}"
    if spec.type == "One2many" and spec.mode == "plain" and not _IDENT.match(spec.inverse):
        return f"{spec.name}: a One2many needs the inverse Many2one field of {spec.comodel} (order_id)."
    if spec.type == "Selection" and spec.mode == "plain":
        if not spec.selection:
            return f"{spec.name}: a selection needs its values (draft:Draft, done:Done)."
        if any(not _IDENT.match(k) or any(c in v for c in "\r\n\0") for k, v in spec.selection):
            return f"{spec.name}: each selection value is key:Label, the key lowercase letters, digits and _."
    if spec.mode == "computed" and any(not _PATH.match(d) for d in spec.depends):
        return f"{spec.name}: the compute dependencies are field names or paths (partner_id.name)."
    return None


def field_line(spec: FieldSpec) -> str:
    """The field's assignment, as one line without indentation."""
    args: list[str] = []
    plain = spec.mode != "related"
    if spec.type == "Selection" and spec.selection and plain:
        args.append("[" + ", ".join(f"({k!r}, {v!r})" for k, v in spec.selection) + "]")
    if spec.type in RELATIONAL and spec.comodel and plain:
        args.append(repr(spec.comodel))
        if spec.type == "One2many" and spec.inverse:
            args.append(repr(spec.inverse))
    if spec.label:
        args.append(f"string={spec.label!r}")
    if spec.mode == "related":
        args.append(f"related={spec.related!r}")
    elif spec.mode == "computed":
        args.append(f"compute={compute_name(spec)!r}")
    if spec.required:
        args.append("required=True")
    return f"{spec.name} = fields.{spec.type}({', '.join(args)})"


def compute_name(spec: FieldSpec) -> str:
    return f"_compute_{spec.name}"


_EMPTY = {"Integer": "0", "Float": "0.0", "Boolean": "False"}


def compute_method(spec: FieldSpec, indent: str, nl: str) -> list[str]:
    """The compute method's lines: ``@api.depends`` (when it has dependencies) and a loop that sets a value."""
    lines = []
    if spec.depends:
        lines.append(f"{indent}@api.depends({', '.join(repr(d) for d in spec.depends)})")
    lines += [f"{indent}def {compute_name(spec)}(self):",
              f"{indent}    for record in self:",
              f"{indent}        record.{spec.name} = {_EMPTY.get(spec.type, 'False')}"]
    return [line + nl for line in lines]


def _is_field(stmt: ast.stmt) -> str | None:
    """The name a ``name = fields.X(...)`` statement assigns (None: not a field)."""
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
        value = stmt.value
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                and isinstance(value.func.value, ast.Name) and value.func.value.id == "fields"):
            return stmt.targets[0].id
    return None


def _assigned(node: ast.ClassDef) -> set[str]:
    names = set()
    for stmt in node.body:
        if isinstance(stmt, ast.Assign):
            names.update(t.id for t in stmt.targets if isinstance(t, ast.Name))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            names.add(stmt.target.id)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(stmt.name)
    return names


def _find_class(text: str, path: str, class_name: str) -> ast.ClassDef:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise EditRefused(f"{path} is not valid Python (line {exc.lineno}): it is not edited.") from exc
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name]
    if len(classes) != 1:
        raise EditRefused(f"{path}: {'no' if not classes else len(classes)} class {class_name} at module level.")
    return classes[0]


def _line_after(lines: list[str], stmt: ast.stmt, path: str) -> int:
    """The index of the line after ``stmt``, which must end its line (a comment may follow)."""
    last = lines[stmt.end_lineno - 1]
    rest = last.encode("utf-8")[stmt.end_col_offset:].decode("utf-8", "ignore").strip()
    if rest and not rest.startswith("#"):
        raise EditRefused(f"{path}, line {stmt.end_lineno}: another statement follows on that line; "
                          "add the fields by hand.")
    return stmt.end_lineno


def _body_indent(lines: list[str], node: ast.ClassDef, path: str) -> str:
    first = node.body[0]
    line = lines[first.lineno - 1]
    indent = line[: len(line) - len(line.lstrip())]
    if first.lineno == node.lineno or not indent:
        raise EditRefused(f"{path}: the class {node.name} is written on one line; add the fields by hand.")
    return indent


def _odoo_import(text: str, needed: set[str]) -> str:
    """``text`` whose ``from odoo import`` names ``needed`` too: a one-line import gets them, in alphabetical
    order; otherwise a line of its own follows the module's imports."""
    tree = ast.parse(text)
    imports = [n for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == "odoo" and n.level == 0]
    have = {a.asname or a.name for n in imports for a in n.names}
    missing = sorted(needed - have)
    if not missing:
        return text
    lines = _lines(text)
    nl = _newline(text)
    one = next((n for n in imports if n.lineno == n.end_lineno and all(a.asname is None for a in n.names)
                and "(" not in lines[n.lineno - 1]), None)
    if one is not None:
        line = lines[one.lineno - 1]
        raw = line.encode("utf-8")
        start = len(raw[:one.col_offset].decode("utf-8"))
        end = len(raw[:one.end_col_offset].decode("utf-8"))
        names = sorted({a.name for a in one.names} | set(missing))
        lines[one.lineno - 1] = line[:start] + f"from odoo import {', '.join(names)}" + line[end:]
        return "".join(lines)
    tops = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    if tops:
        at = tops[-1].end_lineno
    else:
        first = tree.body[0] if tree.body else None
        docstring = (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                     and isinstance(first.value.value, str))
        at = first.end_lineno if docstring else 0
    lines.insert(at, f"from odoo import {', '.join(missing)}{nl}")
    return "".join(lines)


def add_fields_to_class(text: str, path: str, class_name: str, specs: list[FieldSpec]) -> str:
    """The class's text with the fields after its last field (after its leading ``_name``-like attributes when
    it has none), compute methods after its last statement, and the ``odoo`` names they use imported."""
    if not specs:
        raise EditRefused("No field to add.")
    names = [s.name for s in specs]
    if len(set(names)) != len(names):
        raise EditRefused("Each field is added once.")
    for spec in specs:
        if problem := field_problem(spec):
            raise EditRefused(problem)
    node = _find_class(text, path, class_name)
    taken = _assigned(node) & (set(names) | {compute_name(s) for s in specs if s.mode == "computed"})
    if taken:
        raise EditRefused(f"{class_name} already has {', '.join(sorted(taken))}.")
    nl = _newline(text)
    lines = _lines(text)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += nl
    indent = _body_indent(lines, node, path)
    fields_ = [s for s in node.body if _is_field(s)]
    leading: list[ast.stmt] = []
    if fields_:
        at = _line_after(lines, fields_[-1], path)
    else:
        for stmt in node.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)) or (
                    isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
                leading.append(stmt)
            else:
                break
        if leading:
            at = _line_after(lines, leading[-1], path)
        else:
            first = node.body[0]
            decorators = getattr(first, "decorator_list", [])
            at = (decorators[0].lineno if decorators else first.lineno) - 1
    following = next((s for s in node.body if s.lineno > at), None)
    added = [f"{indent}{field_line(s)}{nl}" for s in specs]
    if not fields_ and leading and lines[at - 1].strip():
        added.insert(0, nl)  # the first field: a blank line after _name, _inherit and the like
    if (isinstance(following, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and at < len(lines)
            and lines[at].strip()):
        added.append(nl)  # a blank line before a method
    computed = [s for s in specs if s.mode == "computed"]
    end = _line_after(lines, node.body[-1], path)
    methods: list[str] = []
    for spec in computed:
        methods += [nl, *compute_method(spec, indent, nl)]
    lines[end:end] = methods  # below first, so that ``at`` still points where it did
    lines[at:at] = added
    result = "".join(lines)
    result = _odoo_import(result, {"fields"} | ({"api"} if any(s.depends for s in computed) else set()))
    again = _find_class(result, path, class_name)
    if set(names) - {_is_field(s) for s in again.body}:
        raise EditRefused(f"{path}: the fields could not be placed in {class_name}; add them by hand.")
    return result


def _view_field(spec: FieldSpec, kind: str) -> tuple[str, str] | None:
    """What a view shows of the field: (name, extra attributes); None when that view should not have it."""
    if kind == "list" and spec.type in ("One2many", "Text"):
        return None
    return (spec.name, ' widget="many2many_tags"' if spec.type == "Many2many" else "")


def add_fields(files: Mapping[str, str], path: str, class_name: str, specs: list[FieldSpec],
               views: bool = True) -> Plan:
    """The fields in the class (``path``: the model's file, relative to the module); with ``views``, also in
    the form and the list view of its model when the module's data has exactly one of each."""
    if path not in files:
        raise EditRefused(f"{path} is not a file of the module.")
    text = files[path]
    changes: dict[str, tuple[str | None, str]] = {path: (text, add_fields_to_class(text, path, class_name, specs))}
    notes: list[str] = []
    if views:
        model = _model_of(_find_class(text, path, class_name))
        xml = _data_xml(files) if MANIFEST in files else []
        for kind in ("form", "list"):
            wanted = [v for s in specs if (v := _view_field(s, kind))]
            if not wanted:
                continue
            found = []
            for p in xml:
                try:
                    found += [p] * len(view_arches(files[p], model, kind))
                except ET.ParseError:
                    notes.append(f"{p} is not valid XML: not searched for views.")
            if len(found) != 1:
                notes.append(f"{len(found) or 'No'} {kind} views of {model} in the module's data: "
                             f"{'none' if not found else 'which one is not clear, none'} changed; "
                             "add the fields there by hand.")
                continue
            before, current = changes.get(found[0], (files[found[0]], files[found[0]]))
            after, note = add_view_fields(current, found[0], model, kind, wanted)
            if note:
                notes.append(note)
            changes[found[0]] = (before, after)
    return _plan({p: c for p, c in changes.items() if c[0] != c[1]}, notes)


# ------------------------------------------------------------ the preview
def diff_text(plan: Plan) -> str:
    """The plan as git's unified diff: what the preview shows."""
    out: list[str] = []
    for change in plan.changes:
        old = [] if change.before is None else change.before.splitlines(keepends=True)
        new = change.after.splitlines(keepends=True)
        out.append(f"diff --git a/{change.path} b/{change.path}\n")
        if change.before is None:
            out.append("new file mode 100644\n")
        body = difflib.unified_diff(old, new, "/dev/null" if change.before is None else f"a/{change.path}",
                                    f"b/{change.path}", n=3)
        for line in body:
            line = line.replace("\r\n", "\n")
            out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)
