# SPDX-License-Identifier: GPL-3.0-or-later
"""OQL, the language (docs/architecture/oql.md, sections 3 to 6): text in, the JSON-2 calls that answer it out.

Standard library only, and no I/O: nothing here talks to a server, reads the clock or knows a time zone.

- ``parse``: the statements of a text (``;`` between them, ``--`` comments), each with where it starts and ends.
  Every name keeps its position, so an error points at it.
- ``compile_statement``: one statement checked against the model's fields (``Fields``, what ``fields_get``
  answered) and turned into a ``Plan``. JOINs become dotted paths, the functions of section 5 take their values from
  a ``Context`` the caller fills, and the plan gives the calls: ``web_search_read``, ``search_count``,
  ``formatted_read_group``, and for a change ``search``, ``read``, then ``write``, ``create`` or ``unlink``.

The grammar follows the parser of vvm_oql, by the same author: adapted once, then rewritten for Turbodoo, which
shares no code or package with it. There is no ``CALL``, no server-side function and no vocabulary.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import NamedTuple, Union

from turbodoo.core.livemodels import LiveField

__all__ = ["AGGREGATES", "FUNCTIONS", "GRANULARITIES", "MAX_CHANGE", "Call", "Column", "Compare", "Context",
           "Delete", "Function", "Insert", "Item", "Join", "Logic", "Name", "Not", "OqlError", "OrderTerm", "Plan",
           "Issue", "NotLoaded", "Select", "Suggestions", "Token", "Update", "cell", "compile_statement", "issues",
           "literal", "parse", "statement_at", "suggest", "tokenize"]

MAX_CHANGE = 1000  # records in one UPDATE, DELETE or INSERT (section 6.3)
AGGREGATES = ("count", "sum", "avg", "min", "max")
FUNCTIONS = ("today", "now", "uid", "company")
GRANULARITIES = frozenset({"day", "week", "month", "quarter", "year", "year_number", "quarter_number",
                           "month_number", "iso_week_number", "day_of_year", "day_of_month", "day_of_week",
                           "hour_number", "minute_number", "second_number"})
KEYWORDS = frozenset({
    "SELECT", "FROM", "JOIN", "ON", "AS", "WHERE", "GROUP", "ORDER", "BY", "LIMIT", "OFFSET",
    "UPDATE", "SET", "INSERT", "INTO", "VALUES", "DELETE",
    "AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "ILIKE", "CHILD_OF", "PARENT_OF",
    "ASC", "DESC", "TRUE", "FALSE", "COUNT", "SUM", "AVG", "MIN", "MAX",
})
X2MANY = frozenset({"one2many", "many2many"})
NOT_SETTABLE = X2MANY  # SET and VALUES take plain fields and many2one ids (section 6.3)
NOT_IN_STAR = X2MANY | {"binary"}
DATES = frozenset({"date", "datetime"})
ID = LiveField("id", "integer", "ID", readonly=True)


class OqlError(ValueError):
    """What is wrong, where in the text (``pos``, an index into it), and the closest names when one is unknown."""

    def __init__(self, message: str, pos: int | None = None, suggestions: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.pos = pos
        self.suggestions = tuple(suggestions)


# ------------------------------------------------------------------ the tokens

class Token(NamedTuple):
    kind: str          # "kw", "ident", "string", "number", "op", "eof"
    value: object
    pos: int
    end: int


_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<comment>--[^\n]*)
  | (?P<string>'(?:[^'\\\n]|\\.)*')
  | (?P<number>[-+]?\d+\.\d+|[-+]?\d+)
  | (?P<op><>|<=|>=|!=|=|<|>|\(|\)|,|\*|;|:)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)
""", re.VERBOSE)


def tokenize(source: str) -> list[Token]:
    """The tokens of ``source``, ending with ``eof``; spaces and comments are dropped."""
    tokens: list[Token] = []
    pos, length = 0, len(source)
    while pos < length:
        match = _TOKEN.match(source, pos)
        if not match:
            if source[pos] == "'":
                raise OqlError("this string is not closed: a quote is missing", pos)
            raise OqlError(f"unexpected character {source[pos]!r}", pos)
        kind, text, end = match.lastgroup, match.group(), match.end()
        if kind == "string":
            tokens.append(Token("string", re.sub(r"\\(.)", r"\1", text[1:-1]), pos, end))
        elif kind == "number":
            tokens.append(Token("number", float(text) if "." in text else int(text), pos, end))
        elif kind == "op":
            tokens.append(Token("op", text, pos, end))
        elif kind == "ident":
            upper = text.upper()
            tokens.append(Token("kw", upper, pos, end) if upper in KEYWORDS else Token("ident", text, pos, end))
        pos = end
    tokens.append(Token("eof", None, length, length))
    return tokens


# ------------------------------------------------------------------ the statements

@dataclass(frozen=True)
class Name:
    """A model, a field or a dotted path, and where it is in the text."""

    text: str
    pos: int


@dataclass(frozen=True)
class Function:
    name: str
    args: tuple
    pos: int

    def __str__(self) -> str:
        return f"{self.name}({', '.join(literal(a) for a in self.args)})"


Value = Union[str, int, float, bool, None, tuple, Function]


@dataclass(frozen=True)
class Item:
    """One thing a SELECT shows: ``*``, a path, or an aggregate (``path`` None for ``COUNT(*)``)."""

    path: Name | None = None
    func: str | None = None
    alias: str | None = None
    star: bool = False
    pos: int = 0

    @property
    def label(self) -> str:
        if self.star:
            return "*"
        if self.func is None:
            return self.path.text
        return f"{self.func}({self.path.text if self.path else '*'})"

    @property
    def name(self) -> str:
        return self.alias or self.label

    @property
    def aggregate(self) -> str:
        """The aggregate as ``formatted_read_group`` takes it."""
        return "__count" if self.path is None else f"{self.path.text}:{self.func}"


@dataclass(frozen=True)
class Compare:
    path: Name
    op: str          # Odoo's operator: "=", "!=", "ilike", "not in", "child_of"...
    value: Value


@dataclass(frozen=True)
class Not:
    node: Condition


@dataclass(frozen=True)
class Logic:
    op: str          # "&" or "|"
    parts: tuple


Condition = Union[Compare, Not, Logic]


@dataclass(frozen=True)
class Join:
    model: Name
    alias: str
    left: Name       # alias.field on both sides
    right: Name


@dataclass(frozen=True)
class Group:
    path: Name
    granularity: str | None = None

    @property
    def spec(self) -> str:
        return f"{self.path.text}:{self.granularity}" if self.granularity else self.path.text


@dataclass(frozen=True)
class OrderTerm:
    item: Item
    descending: bool = False


@dataclass(frozen=True)
class _Statement:
    model: Name
    start: int
    end: int
    text: str

    @property
    def changes(self) -> bool:
        return not isinstance(self, Select)


@dataclass(frozen=True)
class Select(_Statement):
    alias: str | None = None
    joins: tuple[Join, ...] = ()
    items: tuple[Item, ...] = ()
    where: Condition | None = None
    group_by: tuple[Group, ...] = ()
    order: tuple[OrderTerm, ...] = ()
    limit: int | None = None
    offset: int | None = None


@dataclass(frozen=True)
class Update(_Statement):
    assignments: tuple[tuple[Name, Value], ...] = ()
    where: Condition | None = None
    limit: int | None = None


@dataclass(frozen=True)
class Insert(_Statement):
    columns: tuple[Name, ...] = ()
    rows: tuple[tuple[Value, ...], ...] = ()


@dataclass(frozen=True)
class Delete(_Statement):
    where: Condition | None = None
    limit: int | None = None


Statement = Union[Select, Update, Insert, Delete]

_COMPARATORS = {"=": "=", "!=": "!=", "<>": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}


def _got(token: Token) -> str:
    return "the end of the statement" if token.kind == "eof" else repr(token.value)


class _Parser:
    def __init__(self, tokens: list[Token], source: str) -> None:
        self.tokens, self.source, self.i = tokens, source, 0

    def peek(self) -> Token:
        return self.tokens[self.i]

    def next(self) -> Token:
        token = self.tokens[self.i]
        self.i += 1
        return token

    def at_kw(self, *words: str) -> bool:
        token = self.peek()
        return token.kind == "kw" and token.value in words

    def at_op(self, *ops: str) -> bool:
        token = self.peek()
        return token.kind == "op" and token.value in ops

    def expect_kw(self, word: str) -> Token:
        token = self.next()
        if token.kind != "kw" or token.value != word:
            raise OqlError(f"expected {word}, got {_got(token)}", token.pos)
        return token

    def expect_op(self, op: str) -> Token:
        token = self.next()
        if token.kind != "op" or token.value != op:
            raise OqlError(f"expected {op!r}, got {_got(token)}", token.pos)
        return token

    def name(self, what: str) -> Name:
        token = self.next()
        if token.kind != "ident":
            hint = " (a keyword cannot be a name)" if token.kind == "kw" else ""
            raise OqlError(f"expected {what}, got {_got(token)}{hint}", token.pos)
        return Name(str(token.value), token.pos)

    def plain_name(self, what: str) -> Name:
        name = self.name(what)
        if "." in name.text:
            raise OqlError(f"expected {what}, without dots, got {name.text!r}", name.pos)
        return name

    def statement(self) -> Statement:
        first = self.peek()
        if self.at_kw("SELECT"):
            parse = self.select
        elif self.at_kw("UPDATE"):
            parse = self.update
        elif self.at_kw("INSERT"):
            parse = self.insert
        elif self.at_kw("DELETE"):
            parse = self.delete
        else:
            raise OqlError(f"expected SELECT, UPDATE, INSERT or DELETE, got {_got(first)}", first.pos)
        fields = parse()
        last = self.tokens[self.i - 1]
        token = self.peek()
        if token.kind != "eof":
            raise OqlError(f"unexpected {_got(token)}: is a ';' missing?", token.pos)
        return fields(first.pos, last.end, self.source[first.pos:last.end])

    # -- SELECT
    def select(self):
        self.expect_kw("SELECT")
        items = self.items()
        self.expect_kw("FROM")
        model = self.name("a model after FROM")
        alias = str(self.next().value) if self.peek().kind == "ident" else None
        joins = []
        while self.at_kw("JOIN"):
            joins.append(self.join())
        where = self.where()
        group_by: list[Group] = []
        if self.at_kw("GROUP"):
            self.next()
            self.expect_kw("BY")
            group_by.append(self.group())
            while self.at_op(","):
                self.next()
                group_by.append(self.group())
        order = self.order()
        limit = self.whole("LIMIT")
        offset = self.whole("OFFSET")
        return lambda start, end, text: Select(model, start, end, text, alias, tuple(joins), tuple(items), where,
                                               tuple(group_by), tuple(order), limit, offset)

    def items(self) -> list[Item]:
        if self.at_op("*"):
            return [Item(star=True, pos=self.next().pos)]
        items = [self.item()]
        while self.at_op(","):
            self.next()
            items.append(self.item())
        return items

    def item(self) -> Item:
        item = self.aggregate()
        if item is None:
            path = self.name("a field")
            item = Item(path=path, pos=path.pos)
        if self.at_kw("AS"):
            self.next()
            item = replace(item, alias=self.plain_name("a name after AS").text)
        return item

    def aggregate(self) -> Item | None:
        token = self.peek()
        if token.kind != "kw" or str(token.value).lower() not in AGGREGATES:
            return None
        self.next()
        func = str(token.value).lower()
        self.expect_op("(")
        if self.at_op("*"):
            star = self.next()
            if func != "count":
                raise OqlError(f"{token.value}(*) is not valid: only COUNT(*); write {token.value}(field)", star.pos)
            path = None
        else:
            path = self.name("a field inside the aggregate")
        self.expect_op(")")
        return Item(path=path, func=func, pos=token.pos)

    def join(self) -> Join:
        self.expect_kw("JOIN")
        model = self.name("a model after JOIN")
        token = self.next()
        if token.kind != "ident":
            raise OqlError("a JOIN needs an alias: JOIN res.partner p ON o.partner_id = p.id", token.pos)
        self.expect_kw("ON")
        left = self.reference()
        self.expect_op("=")
        right = self.reference()
        return Join(model, str(token.value), left, right)

    def reference(self) -> Name:
        name = self.name("alias.field")
        if name.text.count(".") != 1:
            raise OqlError(f"JOIN ... ON takes alias.field on each side, got {name.text!r}", name.pos)
        return name

    def group(self) -> Group:
        path = self.name("a field in GROUP BY")
        if not self.at_op(":"):
            return Group(path)
        self.next()
        token = self.next()
        if token.kind != "ident" or token.value not in GRANULARITIES:
            raise OqlError(f"unknown granularity {_got(token)}", token.pos,
                           difflib.get_close_matches(str(token.value), GRANULARITIES))
        return Group(path, str(token.value))

    def order(self) -> list[OrderTerm]:
        if not self.at_kw("ORDER"):
            return []
        self.next()
        self.expect_kw("BY")
        terms = []
        while True:
            item = self.aggregate()
            if item is None:
                path = self.name("a field in ORDER BY")
                item = Item(path=path, pos=path.pos)
            descending = False
            if self.at_kw("ASC", "DESC"):
                descending = self.next().value == "DESC"
            terms.append(OrderTerm(item, descending))
            if not self.at_op(","):
                return terms
            self.next()

    def whole(self, word: str) -> int | None:
        if not self.at_kw(word):
            return None
        self.next()
        token = self.next()
        if token.kind != "number" or isinstance(token.value, float) or int(token.value) < 0:
            raise OqlError(f"{word} takes a whole number, 0 or more", token.pos)
        return int(token.value)

    # -- UPDATE, INSERT, DELETE
    def update(self):
        self.expect_kw("UPDATE")
        model = self.name("a model after UPDATE")
        self.expect_kw("SET")
        assignments = [self.assignment()]
        while self.at_op(","):
            self.next()
            assignments.append(self.assignment())
        where = self.where()
        limit = self.whole("LIMIT")
        return lambda start, end, text: Update(model, start, end, text, tuple(assignments), where, limit)

    def assignment(self) -> tuple[Name, Value]:
        name = self.plain_name("a field of the model")
        self.expect_op("=")
        return name, self.value()

    def insert(self):
        self.expect_kw("INSERT")
        self.expect_kw("INTO")
        model = self.name("a model after INSERT INTO")
        self.expect_op("(")
        columns = [self.plain_name("a field of the model")]
        while self.at_op(","):
            self.next()
            columns.append(self.plain_name("a field of the model"))
        self.expect_op(")")
        self.expect_kw("VALUES")
        rows = [self.row()]
        while self.at_op(","):
            self.next()
            rows.append(self.row())
        for row, pos in rows:
            if len(row) != len(columns):
                raise OqlError(f"this row has {len(row)} values for {len(columns)} fields", pos)
        return lambda start, end, text: Insert(model, start, end, text, tuple(columns),
                                               tuple(row for row, _ in rows))

    def row(self) -> tuple[tuple, int]:
        pos = self.expect_op("(").pos
        values = [self.value()]
        while self.at_op(","):
            self.next()
            values.append(self.value())
        self.expect_op(")")
        return tuple(values), pos

    def delete(self):
        self.expect_kw("DELETE")
        self.expect_kw("FROM")
        model = self.name("a model after DELETE FROM")
        where = self.where()
        limit = self.whole("LIMIT")
        return lambda start, end, text: Delete(model, start, end, text, where, limit)

    # -- WHERE
    def where(self) -> Condition | None:
        if not self.at_kw("WHERE"):
            return None
        self.next()
        return self.disjunction()

    def disjunction(self) -> Condition:
        parts = [self.conjunction()]
        while self.at_kw("OR"):
            self.next()
            parts.append(self.conjunction())
        return parts[0] if len(parts) == 1 else Logic("|", tuple(parts))

    def conjunction(self) -> Condition:
        parts = [self.negation()]
        while self.at_kw("AND"):
            self.next()
            parts.append(self.negation())
        return parts[0] if len(parts) == 1 else Logic("&", tuple(parts))

    def negation(self) -> Condition:
        if self.at_kw("NOT"):
            self.next()
            return Not(self.negation())
        if self.at_op("("):
            self.next()
            node = self.disjunction()
            self.expect_op(")")
            return node
        return self.comparison()

    def pattern(self) -> str:
        token = self.next()
        if token.kind != "string":
            raise OqlError("this operator takes a pattern in quotes", token.pos)
        return str(token.value)

    def comparison(self) -> Compare:
        path = self.name("a field in WHERE")
        token = self.peek()
        if token.kind == "op" and token.value in _COMPARATORS:
            self.next()
            if token.value == "=" and self.at_kw("LIKE", "ILIKE"):
                return Compare(path, "=" + str(self.next().value).lower(), self.pattern())
            return Compare(path, _COMPARATORS[str(token.value)], self.value())
        if self.at_kw("LIKE", "ILIKE"):
            return Compare(path, str(self.next().value).lower(), self.pattern())
        if self.at_kw("CHILD_OF", "PARENT_OF"):
            return Compare(path, str(self.next().value).lower(), self.value())
        if self.at_kw("NOT"):
            self.next()
            if self.at_kw("LIKE", "ILIKE"):
                return Compare(path, "not " + str(self.next().value).lower(), self.pattern())
            self.expect_kw("IN")
            return Compare(path, "not in", self.row()[0])
        if self.at_kw("IN"):
            self.next()
            return Compare(path, "in", self.row()[0])
        if self.at_kw("IS"):
            self.next()
            negated = self.at_kw("NOT")
            if negated:
                self.next()
            self.expect_kw("NULL")
            return Compare(path, "!=" if negated else "=", None)
        return Compare(path, "!=", False)  # a bare field: it is set

    def value(self) -> Value:
        token = self.next()
        if token.kind in ("string", "number"):
            return token.value
        if token.kind == "kw" and token.value in ("TRUE", "FALSE"):
            return token.value == "TRUE"
        if token.kind == "kw" and token.value == "NULL":
            return None
        if token.kind == "op" and token.value == "(":
            self.i -= 1
            return self.row()[0]
        if token.kind == "ident" and self.at_op("("):
            self.next()
            args = []
            if not self.at_op(")"):
                args.append(self.value())
                while self.at_op(","):
                    self.next()
                    args.append(self.value())
            self.expect_op(")")
            return Function(str(token.value), tuple(args), token.pos)
        raise OqlError(f"expected a value (a 'string', a number, TRUE, FALSE, NULL, a (list) or a function), "
                       f"got {_got(token)}", token.pos)


def _segments(tokens: Sequence[Token]) -> list[list[Token]]:
    """The tokens of each statement (``;`` between them), empty statements left out."""
    segments: list[list[Token]] = [[]]
    for token in tokens:
        if token.kind == "eof":
            break
        if token.kind == "op" and token.value == ";":
            segments.append([])
        else:
            segments[-1].append(token)
    return [s for s in segments if s]


def _parse_segment(segment: list[Token], source: str) -> Statement:
    end = segment[-1].end
    return _Parser([*segment, Token("eof", None, end, end)], source).statement()


def parse(source: str) -> list[Statement]:
    """Every statement of ``source``, in order. A ``;`` inside a string never splits; empty statements are skipped."""
    return [_parse_segment(segment, source) for segment in _segments(tokenize(source))]


def statement_at(source: str, offset: int) -> tuple[int, int] | None:
    """Where the statement that holds ``offset`` starts and ends (the ``;`` around it), without parsing it: what
    Run runs at the cursor. None when there is only space or comments there."""
    try:
        tokens = tokenize(source)
    except OqlError:
        return None
    start = None
    end = None
    for token in tokens:
        if token.kind == "eof" or (token.kind == "op" and token.value == ";"):
            if start is not None and (offset <= token.pos or token.kind == "eof"):
                return start, end
            start = end = None
            if token.kind == "eof":
                return None
            continue
        if start is None:
            start = token.pos
        end = token.end
    return None


# ------------------------------------------------------------------ the functions

@dataclass(frozen=True)
class Context:
    """What the functions need, given by the caller: the core never reads the clock or a time zone."""

    today: date | None = None        # today in the API user's time zone
    now: datetime | None = None      # now, in UTC
    uid: int | None = None
    company: int | None = None


def _whole_arg(function: Function) -> int:
    if not function.args:
        return 0
    if len(function.args) > 1 or not isinstance(function.args[0], int) or isinstance(function.args[0], bool):
        raise OqlError(f"{function.name}() takes at most one whole number", function.pos)
    return function.args[0]


def _evaluate(function: Function, context: Context) -> Value:
    name = function.name
    if name not in FUNCTIONS:
        raise OqlError(f"unknown function {name}()", function.pos,
                       [f"{n}()" for n in difflib.get_close_matches(name, FUNCTIONS)])
    if name in ("uid", "company") and function.args:
        raise OqlError(f"{name}() takes no argument", function.pos)
    value = getattr(context, name)
    if value is None:
        raise OqlError(f"{name}() is not known yet: connect to the instance first", function.pos)
    if name == "today":
        return (value + timedelta(days=_whole_arg(function))).isoformat()
    if name == "now":
        return (value + timedelta(hours=_whole_arg(function))).strftime("%Y-%m-%d %H:%M:%S")
    return value


def _resolve(value: Value, context: Context, seen: list) -> Value:
    if isinstance(value, Function):
        result = _evaluate(value, context)
        seen.append((str(value), result))
        return result
    if isinstance(value, tuple):
        return tuple(_resolve(v, context, seen) for v in value)
    return value


def literal(value: object) -> str:
    """A value as OQL writes it: what Undo's statements and the preview show."""
    if isinstance(value, str):
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, tuple):
        return "(" + ", ".join(literal(v) for v in value) + ")"
    return str(value)


# ------------------------------------------------------------------ the plan

Fields = Callable[[str], "Mapping[str, LiveField] | None"]  # a model's fields, None for an unknown model


@dataclass(frozen=True)
class Call:
    """One JSON-2 request: ``POST /json/2/<model>/<method>`` with ``params`` as its body (``ids`` among them)."""

    model: str
    method: str
    params: Mapping[str, object]


@dataclass(frozen=True)
class Column:
    """One column of the results: its title, and the key of its value in a result row."""

    name: str
    key: str
    field: LiveField | None = None   # None for an aggregate
    path: str | None = None          # the dotted path of a field (records: nested in the row along it)


@dataclass(frozen=True)
class Plan:
    """What a statement asks of the server. ``kind`` is ``records``, ``count``, ``groups``, ``update``,
    ``insert`` or ``delete``. The calls are built here; the service sends them (and the confirmation of a change,
    section 6, is the service's and the window's)."""

    kind: str
    statement: Statement
    model: str
    domain: list = field(default_factory=list)
    columns: tuple[Column, ...] = ()
    order: str | None = None
    limit: int | None = None
    offset: int = 0
    functions: tuple[tuple[str, object], ...] = ()   # each function as written, and its value
    values: Mapping[str, object] | None = None       # UPDATE: field -> new value
    rows: tuple[Mapping[str, object], ...] = ()      # INSERT: the records to create
    specification: Mapping[str, object] | None = None
    groupby: tuple[str, ...] = ()
    aggregates: tuple[str, ...] = ()

    @property
    def changes(self) -> bool:
        return self.kind in ("update", "insert", "delete")

    def window(self, offset: int, limit: int) -> tuple[int, int] | None:
        """``offset`` and ``limit`` of one page, inside the statement's own OFFSET and LIMIT; None past its end."""
        if self.limit is not None:
            limit = min(limit, self.limit - offset)
        if limit <= 0:
            return None
        return self.offset + offset, limit

    def page(self, offset: int, limit: int) -> Call | None:
        """``records`` and ``groups``: one page of results; None past the statement's LIMIT."""
        window = self.window(offset, limit)
        if window is None:
            return None
        start, size = window
        if self.kind == "records":
            return Call(self.model, "web_search_read", {"domain": self.domain, "specification": self.specification,
                                                        "offset": start, "limit": size, "order": self.order})
        if self.kind == "groups":
            return Call(self.model, "formatted_read_group", {
                "domain": self.domain, "groupby": list(self.groupby), "aggregates": list(self.aggregates),
                "offset": start, "limit": size, "order": self.order})
        raise ValueError(f"a {self.kind} plan has no pages")

    def count(self) -> Call:
        """How many records the domain matches (``count``, and the preview of a change)."""
        if self.kind not in ("records", "count", "update", "delete"):
            raise ValueError(f"a {self.kind} plan has no count")
        return Call(self.model, "search_count", {"domain": self.domain})

    def search(self) -> Call:
        """UPDATE and DELETE: the ids the change would touch, one more than ``MAX_CHANGE`` at most, so that the
        preview sees when there are too many."""
        if self.kind not in ("update", "delete"):
            raise ValueError(f"a {self.kind} plan searches no ids")
        limit = MAX_CHANGE + 1 if self.limit is None else min(self.limit, MAX_CHANGE + 1)
        return Call(self.model, "search", {"domain": self.domain, "limit": limit, "order": "id"})

    def read(self, ids: Sequence[int]) -> Call:
        """UPDATE and DELETE: what the preview shows of the records, and the journal keeps (for UPDATE the old
        values of the fields it sets)."""
        if self.kind not in ("update", "delete"):
            raise ValueError(f"a {self.kind} plan reads no records")
        fields = ["display_name", *(self.values or {})]
        return Call(self.model, "read", {"ids": list(ids), "fields": fields})

    def change(self, ids: Sequence[int] = ()) -> Call:
        """The change itself, on the ids of the preview (never the domain again: section 6.3)."""
        if self.kind == "update":
            return Call(self.model, "write", {"ids": list(ids), "vals": dict(self.values or {})})
        if self.kind == "delete":
            return Call(self.model, "unlink", {"ids": list(ids)})
        if self.kind == "insert":
            return Call(self.model, "create", {"vals_list": [dict(row) for row in self.rows]})
        raise ValueError("a SELECT changes nothing")


def _shown_value(value: object) -> object:
    """A relational value as a person reads it: a name for a many2one, names for an x2many."""
    if isinstance(value, dict):
        return value.get("display_name", value.get("id"))
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], int) and isinstance(value[1], str):
        return value[1]  # formatted_read_group's many2one: [id, name]
    if isinstance(value, list):
        return [_shown_value(v) for v in value]
    return value


def cell(plan: Plan, row: Mapping[str, object], column: Column) -> object:
    """One cell of a result row: ``records`` rows are nested along the column's path, ``groups`` rows are flat."""
    if plan.kind == "records" and column.path:
        value: object = row
        for part in column.path.split("."):
            if isinstance(value, list):  # an x2many on the way: its records' values
                value = [v.get(part) if isinstance(v, dict) else None for v in value]
            elif isinstance(value, dict):
                value = value.get(part)
            else:
                return None
        return _shown_value(value)
    return _shown_value(row.get(column.key))


# ------------------------------------------------------------------ checking and compiling

class _Checker:
    def __init__(self, fields: Fields, models: Collection[str]) -> None:
        self.fields, self.models = fields, models

    def model(self, name: Name) -> Mapping[str, LiveField]:
        found = self.fields(name.text)
        if found is None:
            raise OqlError(f"unknown model {name.text!r}", name.pos,
                           difflib.get_close_matches(name.text, list(self.models)))
        return found

    def path(self, model: str, name: Name, *, through: Collection[str] | None = None) -> LiveField:
        """The field at the end of ``name``'s dotted path from ``model``. ``through`` limits the relational types a
        path may cross (SELECT: many2one only); None lets it cross any."""
        fields = self.fields(model) or {}
        parts = name.text.split(".")
        pos = name.pos
        current = model
        for i, part in enumerate(parts):
            found = fields.get(part) or (ID if part == "id" else None)
            if found is None:
                raise OqlError(f"{current} has no field {part!r}", pos,
                               difflib.get_close_matches(part, list(fields)))
            if i == len(parts) - 1:
                return found
            if not found.relation:
                raise OqlError(f"{current}.{part} is a {found.type} field: a path cannot go on from it", pos)
            if through is not None and found.type not in through:
                raise OqlError(f"{current}.{part} is a {found.type} field: here a path goes through many2one "
                               "fields only", pos)
            current = found.relation
            fields = self.fields(current) or {}
            pos += len(part) + 1
        raise AssertionError("unreachable")


def _domain(node: Condition | None, context: Context, seen: list, check: Callable[[Name], LiveField]) -> list:
    if node is None:
        return []
    if isinstance(node, Compare):
        check(node.path)
        value = _resolve(node.value, context, seen)
        value = False if value is None else list(value) if isinstance(value, tuple) else value
        return [[node.path.text, node.op, value]]
    if isinstance(node, Not):
        return ["!", *_domain(node.node, context, seen, check)]
    parts = [_domain(part, context, seen, check) for part in node.parts]
    result: list = [node.op] * (len(parts) - 1)
    for part in parts:
        result += part
    return result


def _and(*domains: list) -> list:
    domains = tuple(d for d in domains if d)
    result: list = ["&"] * (len(domains) - 1) if domains else []
    for domain in domains:
        result += domain
    return result


def _rename(name: Name, paths: Mapping[str, str]) -> Name:
    head, _, rest = name.text.partition(".")
    if head not in paths or not rest:
        return name
    prefix = paths[head]
    if rest == "id":
        return Name(prefix or "id", name.pos)
    return Name(f"{prefix}.{rest}" if prefix else rest, name.pos + len(head) + 1)


def _rename_condition(node: Condition | None, paths: Mapping[str, str]) -> Condition | None:
    if node is None:
        return None
    if isinstance(node, Compare):
        return replace(node, path=_rename(node.path, paths))
    if isinstance(node, Not):
        return Not(_rename_condition(node.node, paths))
    return Logic(node.op, tuple(_rename_condition(part, paths) for part in node.parts))


def _without_joins(statement: Select) -> tuple[Select, list]:
    """The SELECT with every alias.field written as a dotted path from the FROM model, and a condition per JOIN
    that its link is set (a JOIN keeps only the records that have one)."""
    if not statement.joins and not statement.alias:
        return statement, []
    paths: dict[str, str] = {}
    if statement.alias:
        paths[statement.alias] = ""
    if statement.joins and not statement.alias:
        raise OqlError("give the FROM model an alias to use JOIN: FROM sale.order o JOIN ...", statement.model.pos)
    links = []
    for join in statement.joins:
        (la, lf), (ra, rf) = join.left.text.split("."), join.right.text.split(".")
        if la == join.alias and lf == "id":
            parent, link, where = ra, rf, join.right
        elif ra == join.alias and rf == "id":
            parent, link, where = la, lf, join.left
        else:
            raise OqlError(f"JOIN ... ON is parent.field = {join.alias}.id: a many2one of a model already in the "
                           "query", join.left.pos)
        if parent not in paths:
            raise OqlError(f"unknown alias {parent!r}", where.pos)
        if join.alias in paths:
            raise OqlError(f"the alias {join.alias!r} is used twice", join.model.pos)
        paths[join.alias] = f"{paths[parent]}.{link}" if paths[parent] else link
        links.append((Name(paths[join.alias], where.pos), join))

    def item(i: Item) -> Item:
        return replace(i, path=_rename(i.path, paths)) if i.path is not None else i

    resolved = replace(statement, joins=(), alias=None, items=tuple(item(i) for i in statement.items),
                       where=_rename_condition(statement.where, paths),
                       group_by=tuple(replace(g, path=_rename(g.path, paths)) for g in statement.group_by),
                       order=tuple(replace(t, item=item(t.item)) for t in statement.order))
    return resolved, links


def _specification(columns: Sequence[Column]) -> dict:
    spec: dict = {"id": {}}
    for column in columns:
        parts = column.path.split(".")
        node = spec
        for part in parts[:-1]:
            node = node.setdefault(part, {}).setdefault("fields", {})
        leaf = node.setdefault(parts[-1], {})
        if column.field is not None and column.field.relation:
            leaf.setdefault("fields", {})["display_name"] = {}
    return spec


def _compile_select(statement: Select, checker: _Checker, context: Context, seen: list) -> Plan:
    fields = checker.model(statement.model)
    model = statement.model.text
    statement_, links = _without_joins(statement)
    for name, join in links:
        target = checker.path(model, name, through=("many2one",))
        if target.type != "many2one" or target.relation != join.model.text:
            raise OqlError(f"{model}.{name.text} is not a many2one to {join.model.text}", name.pos)
    domain = _and(_domain(statement_.where, context, seen, lambda n: checker.path(model, n)),
                  _and(*([[n.text, "!=", False]] for n, _ in links)))
    m2o = ("many2one",)
    aggregates = [i for i in statement_.items if i.func is not None]
    if statement_.group_by or aggregates:
        if any(i.star for i in statement_.items):
            raise OqlError("SELECT * cannot be grouped: name the fields", statement_.items[0].pos)
        groups = {g.path.text: g for g in statement_.group_by}
        for group in statement_.group_by:
            found = checker.path(model, group.path, through=m2o)
            if group.granularity and found.type not in DATES:
                raise OqlError(f"{group.path.text} is a {found.type} field: a granularity needs a date or datetime",
                               group.path.pos)
        columns = []
        for item in statement_.items:
            if item.func is None:
                group = groups.get(item.path.text)
                if group is None:
                    raise OqlError(f"{item.path.text} is not in GROUP BY: group by it or aggregate it",
                                   item.pos)
                columns.append(Column(item.name, group.spec, checker.path(model, item.path, through=m2o)))
            else:
                if item.path is not None:
                    found = checker.path(model, item.path, through=m2o)
                    if item.func in ("sum", "avg") and found.type not in ("integer", "float", "monetary"):
                        raise OqlError(f"{item.func.upper()} needs a number, and {item.path.text} is a {found.type} "
                                       "field", item.path.pos)
                columns.append(Column(item.name, item.aggregate))
        order = []
        for term in statement_.order:
            if term.item.func is not None:
                key = term.item.aggregate
            else:
                group = groups.get(term.item.path.text)
                if group is None:
                    raise OqlError(f"{term.item.path.text} is not in GROUP BY: a grouped result is ordered by its "
                                   "groups or its aggregates", term.item.pos)
                key = group.spec
            order.append(f"{key} {'desc' if term.descending else 'asc'}")
        if not statement_.group_by and len(columns) == 1 and columns[0].key == "__count":
            return Plan("count", statement, model, domain, tuple(columns), functions=tuple(seen))
        return Plan("groups", statement, model, domain, tuple(columns), ", ".join(order) or None,
                    statement_.limit, statement_.offset or 0, tuple(seen),
                    groupby=tuple(g.spec for g in statement_.group_by),
                    aggregates=tuple(dict.fromkeys(c.key for c in columns if c.field is None)))
    if any(i.star for i in statement_.items):
        names = sorted(n for n, f in fields.items() if f.type not in NOT_IN_STAR and n not in ("id", "display_name"))
        names = [n for n in ("id", "display_name") if n in fields or n == "id"] + names
        columns = [Column(n, n, fields.get(n) or ID, n) for n in names]
    else:
        columns = []
        for item in statement_.items:
            found = checker.path(model, item.path, through=m2o)
            columns.append(Column(item.name, item.path.text, found, item.path.text))
    order = []
    for term in statement_.order:
        if term.item.func is not None:
            raise OqlError("ORDER BY an aggregate needs GROUP BY or an aggregate in SELECT", term.item.pos)
        if "." in term.item.path.text:
            raise OqlError("ORDER BY takes a field of the model itself, not a path", term.item.pos)
        checker.path(model, term.item.path)
        order.append(f"{term.item.path.text} {'desc' if term.descending else 'asc'}")
    return Plan("records", statement, model, domain, tuple(columns), ", ".join(order) or None, statement_.limit,
                statement_.offset or 0, tuple(seen), specification=_specification(columns))


def _settable(checker: _Checker, model: str, name: Name, value: Value) -> object:
    found = checker.path(model, name)
    if name.text == "id" or found.type in NOT_SETTABLE:
        raise OqlError(f"{model}.{name.text} cannot be set here: plain fields and many2one ids only", name.pos)
    if isinstance(value, tuple):
        raise OqlError(f"a list is not a value for {name.text}", name.pos)
    if found.type == "many2one" and value is not None and (not isinstance(value, int) or isinstance(value, bool)):
        raise OqlError(f"{name.text} is a many2one: its value is a record id, or NULL", name.pos)
    return False if value is None else value


def _no_repeats(names: Sequence[Name]) -> None:
    seen: set[str] = set()
    for name in names:
        if name.text in seen:
            raise OqlError(f"{name.text} is given twice", name.pos)
        seen.add(name.text)


def compile_statement(statement: Statement, fields: Fields, context: Context = Context(), *,
                      models: Collection[str] = ()) -> Plan:
    """The plan of one parsed statement, every name checked against ``fields`` (``models`` only gives
    suggestions for an unknown model). Raises ``OqlError``, with the position in the statement's source."""
    checker = _Checker(fields, models)
    seen: list = []
    if isinstance(statement, Select):
        return _compile_select(statement, checker, context, seen)
    checker.model(statement.model)
    model = statement.model.text
    if isinstance(statement, Insert):
        _no_repeats(statement.columns)
        if len(statement.rows) > MAX_CHANGE:
            raise OqlError(f"at most {MAX_CHANGE} records in one INSERT", statement.start)
        rows = tuple({c.text: _settable(checker, model, c, _resolve(v, context, seen))
                      for c, v in zip(statement.columns, row)} for row in statement.rows)
        return Plan("insert", statement, model, functions=tuple(seen), rows=rows)
    if statement.where is None:
        word = "UPDATE" if isinstance(statement, Update) else "DELETE"
        raise OqlError(f"{word} needs a WHERE; to change every record, say so: WHERE id > 0", statement.start)
    domain = _domain(statement.where, context, seen, lambda n: checker.path(model, n))
    if isinstance(statement, Update):
        _no_repeats([name for name, _ in statement.assignments])
        values = {name.text: _settable(checker, model, name, _resolve(value, context, seen))
                  for name, value in statement.assignments}
        return Plan("update", statement, model, domain, limit=statement.limit, functions=tuple(seen), values=values)
    return Plan("delete", statement, model, domain, limit=statement.limit, functions=tuple(seen))


# ------------------------------------------------------------------ the editor: problems and completion

class NotLoaded(Exception):
    """Raised by a ``Fields`` callable for a model whose fields are not read yet: the caller reads them, or skips
    what needs them."""

    def __init__(self, model: str) -> None:
        super().__init__(model)
        self.model = model


CHECK_CONTEXT = Context(date(2000, 1, 1), datetime(2000, 1, 1), 1, 1)  # values only to check names, never sent


@dataclass(frozen=True)
class Issue:
    """A problem of the text, as the editor underlines it: ``start`` and ``end`` offsets."""

    start: int
    end: int
    message: str
    severity: str = "error"


def _issue(source: str, error: OqlError, fallback: int) -> Issue:
    pos = error.pos if error.pos is not None else fallback
    match = re.match(r"'(?:[^'\\\n]|\\.)*'?|[A-Za-z_][\w.]*|\S", source[pos:])
    end = pos + (len(match.group()) if match else 1)
    message = str(error)
    if error.suggestions:
        message += f" (did you mean {', '.join(error.suggestions[:3])}?)"
    return Issue(pos, max(end, pos + 1), message)


def issues(source: str, fields: Fields | None = None, context: Context = CHECK_CONTEXT) -> list[Issue]:
    """The problems of every statement of ``source``: its syntax, and with ``fields`` its names (a statement
    whose models are not read yet, ``NotLoaded``, is checked for its syntax only)."""
    try:
        tokens = tokenize(source)
    except OqlError as error:
        return [_issue(source, error, 0)]
    found = []
    for segment in _segments(tokens):
        try:
            statement = _parse_segment(segment, source)
            if fields is not None:
                compile_statement(statement, fields, context)
        except OqlError as error:
            found.append(_issue(source, error, segment[0].pos))
        except NotLoaded:
            continue
    return found


@dataclass(frozen=True)
class Suggestions:
    """What may be written at the cursor: the items replace ``source[start:cursor]`` (``prefix``). ``need`` names
    a model whose fields must be read first (then ask again)."""

    start: int
    prefix: str
    items: tuple[tuple[str, str], ...] = ()   # (what is written, what it is)
    need: str | None = None


STATEMENTS = ("SELECT", "UPDATE", "INSERT INTO", "DELETE FROM")
CLAUSES = ("FROM", "JOIN", "ON", "WHERE", "AND", "OR", "NOT", "IN", "IS NULL", "IS NOT NULL", "LIKE", "ILIKE",
           "GROUP BY", "ORDER BY", "ASC", "DESC", "LIMIT", "OFFSET", "SET", "VALUES", "AS", "COUNT(*)", "SUM(",
           "AVG(", "MIN(", "MAX(", "TRUE", "FALSE", "NULL", "CHILD_OF", "PARENT_OF")
_MODEL_AFTER = frozenset({"FROM", "JOIN", "UPDATE", "INTO"})
_WORD = re.compile(r"[A-Za-z_][\w.]*$")


def _models_and_aliases(tokens: Sequence[Token]) -> tuple[str | None, dict[str, str]]:
    """The statement's model (after FROM, UPDATE or INTO) and its aliases (FROM m a, JOIN m a)."""
    model, aliases = None, {}
    for i, token in enumerate(tokens[:-1]):
        if token.kind == "kw" and token.value in _MODEL_AFTER and tokens[i + 1].kind == "ident":
            name = str(tokens[i + 1].value)
            if token.value != "JOIN" and model is None:
                model = name
            following = tokens[i + 2] if i + 2 < len(tokens) else None
            if token.value in ("FROM", "JOIN") and following is not None and following.kind == "ident":
                aliases[str(following.value)] = name
    return model, aliases


def suggest(source: str, offset: int, models: Mapping[str, str], fields: Fields) -> Suggestions:
    """What may be written at ``offset``: statement keywords at the start, models after FROM, JOIN, UPDATE and
    INTO, otherwise the fields along the dotted path being written (through aliases and many2one fields) and
    the clauses. ``models`` maps each model to its description; ``fields`` may raise ``NotLoaded``."""
    match = _WORD.search(source[:offset])
    word = match.group() if match else ""
    start = offset - len(word)
    try:
        before = [t for t in tokenize(source[:start]) if t.kind != "eof"]
    except OqlError:
        return Suggestions(offset, "")  # inside a string
    try:
        whole = [t for t in tokenize(source) if t.kind != "eof"]
    except OqlError:
        whole = before
    last_semicolon = max((i for i, t in enumerate(before) if t.kind == "op" and t.value == ";"), default=-1)
    before = before[last_semicolon + 1:]
    statement = [t for t in whole if t.pos >= (before[0].pos if before else start)]
    cut = next((i for i, t in enumerate(statement) if t.kind == "op" and t.value == ";" and t.pos >= start), None)
    statement = statement[:cut]
    upper = word.upper()

    def keywords(choices: Sequence[str]) -> list[tuple[str, str]]:
        return [(k, "keyword") for k in choices if k.startswith(upper)] if word else [(k, "keyword") for k in choices]

    if not before:
        return Suggestions(start, word, tuple(keywords(STATEMENTS)))
    previous = before[-1]
    if previous.kind == "kw" and previous.value in _MODEL_AFTER:
        low = word.lower()
        names = sorted(m for m in models if low in m.lower())
        names.sort(key=lambda m: not m.lower().startswith(low))
        return Suggestions(start, word, tuple((m, models[m]) for m in names))
    model, aliases = _models_and_aliases(statement)
    head, _, last = word.rpartition(".")
    parts = head.split(".") if head else []
    current = model
    if parts and parts[0] in aliases:
        current = aliases[parts.pop(0)]
    if current is None:
        return Suggestions(start + len(head) + (1 if head else 0), last, tuple(keywords(CLAUSES)))
    try:
        for part in parts:
            found = (fields(current) or {}).get(part)
            if found is None or not found.relation:
                return Suggestions(offset, "")
            current = found.relation
        known = fields(current) or {}
    except NotLoaded as missing:
        return Suggestions(start, word, need=missing.model)
    low = last.lower()
    items = [(name, f.describe()) for name, f in sorted(known.items()) if low in name.lower()]
    items.sort(key=lambda item: not item[0].lower().startswith(low))
    if not head:
        items += [a for a in [(alias, f"alias of {m}") for alias, m in aliases.items()] if a[0].startswith(last)]
        if word:
            items += keywords(CLAUSES)
    return Suggestions(offset - len(last), last, tuple(items))

