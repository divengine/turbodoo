# SPDX-License-Identifier: GPL-3.0-or-later
"""The symbols of a Python source, with Odoo's structures named: what Explorer and Outline show.

Python's own ``ast`` reads the text; nothing is imported or run. A symbol is a
class, a function, a method, or, in an Odoo model, its ``_name``, ``_inherit``
and its field declarations. Positions are 0-based rows and *character*
columns, as the editor counts them (``ast`` counts UTF-8 bytes).

A model is a class whose bases include ``models.Model``, ``models.TransientModel``
or ``models.AbstractModel`` (or those names imported directly). Its label shows
the model it defines or extends: ``SaleOrder [sale.order]``, or
``ResPartner (inherits res.partner)``.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field

MODEL_BASES = {"Model": "model", "TransientModel": "transient", "AbstractModel": "abstract"}
MODEL_ATTRIBUTES = ("_name", "_inherit", "_inherits", "_description", "_rec_name", "_order", "_table")
RELATIONAL = {"Many2one", "One2many", "Many2many"}


@dataclass
class Symbol:
    kind: str     # class, model, transient, abstract, method, function, field, attribute
    name: str
    detail: str   # "(self, vals)", "Char", "Many2one → res.partner", "'sale.order'"
    row: int      # 0-based, where the name is
    column: int   # in characters
    end_row: int  # the last row of its body
    children: list[Symbol] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.kind in ("method", "function"):
            return f"{self.name}{self.detail}"
        if self.kind in ("field", "attribute"):
            return f"{self.name}: {self.detail}" if self.kind == "field" else f"{self.name} = {self.detail}"
        return f"{self.name} {self.detail}".rstrip()

    @property
    def key(self) -> str:
        """What finds the same symbol again after an edit."""
        return f"{self.kind}:{self.name}"


@dataclass
class Outline:
    symbols: list[Symbol]
    error: str | None = None  # a syntax error: the symbols are then those of the last good parse, or none


def walk(symbols: list[Symbol], depth: int = 0) -> Iterator[tuple[int, Symbol]]:
    for symbol in symbols:
        yield depth, symbol
        yield from walk(symbol.children, depth + 1)


def innermost(symbols: list[Symbol], row: int) -> list[Symbol]:
    """The chain of symbols that hold ``row``, outermost first (the editor's cursor -> the outline's bar)."""
    chain: list[Symbol] = []
    level = symbols
    while True:
        found = next((s for s in level if s.row <= row <= s.end_row), None)
        if found is None:
            return chain
        chain.append(found)
        level = found.children


class _Columns:
    """Byte offsets of ``ast`` as character columns."""

    def __init__(self, text: str) -> None:
        self.lines = text.splitlines()

    def char(self, row: int, byte_col: int) -> int:
        if not 0 <= row < len(self.lines):
            return byte_col
        line = self.lines[row]
        return len(line.encode("utf-8")[:byte_col].decode("utf-8", "replace")) if not line.isascii() else byte_col

    def name_at(self, row: int, byte_col: int, name: str) -> int:
        """The column of ``name`` in ``class name`` / ``def name``, after ``byte_col``."""
        column = self.char(row, byte_col)
        if 0 <= row < len(self.lines):
            found = self.lines[row].find(name, column)
            if found >= 0:
                return found
        return column


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _literal(node: ast.AST | None) -> str:
    """A short text for a constant, a list of constants or a name."""
    if node is None:
        return ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return ", ".join(_literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return ", ".join(_literal(k) for k in node.keys if k is not None)
    return ast.unparse(node)


def _model_kind(node: ast.ClassDef) -> str | None:
    for base in node.bases:
        name = _dotted(base)
        last = name.rsplit(".", 1)[-1]
        if last in MODEL_BASES and (name == last or name.endswith(f"models.{last}")):
            return MODEL_BASES[last]
    return None


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    names = [a.arg for a in (*args.posonlyargs, *args.args)]
    if args.vararg:
        names.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        names.append("*")
    names += [a.arg for a in args.kwonlyargs]
    if args.kwarg:
        names.append("**" + args.kwarg.arg)
    return f"({', '.join(names)})"


def _api_decorators(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """``@api.depends('a', 'b')`` and friends, shortened: Odoo's way of saying when a method runs."""
    found = []
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        name = _dotted(target)
        if name.startswith("api."):
            found.append("@" + name[4:])
    return " " + " ".join(found) if found else ""


def _field(value: ast.AST) -> str | None:
    """``fields.Many2one('res.partner', ...)`` -> ``Many2one → res.partner``; None if not a field."""
    if not isinstance(value, ast.Call):
        return None
    name = _dotted(value.func)
    if not name.startswith("fields.") or name.count(".") != 1:
        return None
    kind = name.split(".", 1)[1]
    if kind in RELATIONAL:
        comodel = next((k.value for k in value.keywords if k.arg == "comodel_name"), None)
        comodel = comodel if comodel is not None else (value.args[0] if value.args else None)
        target = _literal(comodel) if isinstance(comodel, ast.Constant) else ""
        return f"{kind} → {target}" if target else kind
    return kind


def _function(node: ast.FunctionDef | ast.AsyncFunctionDef, kind: str, cols: _Columns) -> Symbol:
    row = node.lineno - 1
    return Symbol(kind, node.name, _signature(node) + _api_decorators(node), row,
                  cols.name_at(row, node.col_offset, node.name), (node.end_lineno or node.lineno) - 1)


def _class(node: ast.ClassDef, cols: _Columns) -> Symbol:
    model = _model_kind(node)
    row = node.lineno - 1
    members: list[Symbol] = []
    values: dict[str, str] = {}
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            members.append(_function(item, "method", cols))
        elif isinstance(item, ast.ClassDef):
            members.append(_class(item, cols))
        elif isinstance(item, (ast.Assign, ast.AnnAssign)) and model is not None:
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            for target in targets:
                if not isinstance(target, ast.Name) or item.value is None:
                    continue
                trow = target.lineno - 1
                column = cols.char(trow, target.col_offset)
                end = (item.end_lineno or item.lineno) - 1
                if target.id in MODEL_ATTRIBUTES:
                    values[target.id] = _literal(item.value)
                    shown = ast.unparse(item.value)
                    shown = shown if len(shown) <= 60 else shown[:57] + "..."
                    members.append(Symbol("attribute", target.id, shown, trow, column, end))
                elif (kind := _field(item.value)) is not None:
                    members.append(Symbol("field", target.id, kind, trow, column, end))
    if model is None:
        detail = ""
    elif "_name" in values:
        detail = f"[{values['_name']}]"
    elif "_inherit" in values:
        detail = f"(inherits {values['_inherit']})"
    else:
        detail = f"({model})"
    return Symbol(model or "class", node.name, detail, row, cols.name_at(row, node.col_offset, node.name),
                  (node.end_lineno or node.lineno) - 1, members)


def outline(text: str) -> Outline:
    """The symbols of ``text``; a syntax error gives no symbols and the error, for the caller to show."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return Outline([], f"line {exc.lineno}: {exc.msg}")
    except (ValueError, RecursionError) as exc:  # a null byte, a pathologically deep expression
        return Outline([], str(exc))
    cols = _Columns(text)
    symbols: list[Symbol] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            symbols.append(_class(node, cols))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(_function(node, "function", cols))
    return Outline(symbols)


# kind -> one letter, as Divide's outline draws it
ICONS = {"class": "C", "model": "M", "transient": "W", "abstract": "A", "method": "m", "function": "f",
         "field": "F", "attribute": "a"}
