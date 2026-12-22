# SPDX-License-Identifier: GPL-3.0-or-later
"""Odoo models as the source declares them: classes, fields, inheritance and relations, read with ``ast``.

Nothing is imported or run. ``turbodoo.services.models`` reads the addons' Python files and hands their text
here.

- ``declarations(text, module, path)``: the model classes of one file (``ModelDecl``), each with ``_name``,
  ``_inherit``, ``_inherits``, ``_description``, its kind (model, transient, abstract) and its fields
  (``FieldDecl``: type, comodel, inverse field, related, compute, inverse, string, delegate), with the file,
  1-based line and character column of each name.
- ``ModelIndex.build(decls, order)``: the models of every scanned addon. A class with a ``_name`` that its
  ``_inherit`` does not name **defines** that model; a class without ``_name`` (or naming one of its
  ``_inherit``) **extends** it; the other ``_inherit`` names are **parents** whose fields it copies.
  Declarations are applied in the addons' load order (``order``), so the last declaration of a field is
  the one Odoo keeps.
- What static reading cannot settle stays explicit (``Unresolved``): an extension of a model no scanned
  addon defines, a parent, a comodel or an ``_inherits`` target that is not there, an ``_name`` or
  ``_inherit`` computed at import time, a model class with neither.
- ``ModelIndex.neighbourhood(model, depth)``: the models related to one, at most ``depth`` (1 or 2) steps
  away and ``max_nodes`` in all: never the whole graph. ``relation_lines`` draws it as a text tree.
"""

from __future__ import annotations

import ast
import enum
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

SCHEMA = 1
MODEL_BASES = {"Model": "model", "TransientModel": "transient", "AbstractModel": "abstract"}
RELATIONAL = {"Many2one": "many2one", "One2many": "one2many", "Many2many": "many2many"}
# where ``string`` is among the positional arguments of each relational type
STRING_AT = {"Many2one": 1, "One2many": 2, "Many2many": 4}
MAX_DEPTH = 2


@dataclass(frozen=True)
class FieldDecl:
    name: str
    type: str                       # Char, Many2one... as written after ``fields.``
    line: int                       # 1-based
    column: int                     # 0-based, in characters
    comodel: str | None = None      # relational fields: the related model
    inverse_name: str | None = None  # One2many: the comodel's Many2one back
    related: str | None = None
    compute: str | None = None      # a method's name ("<lambda>" for one)
    inverse: str | None = None
    string: str | None = None
    delegate: bool = False
    groups: str | None = None       # ``groups=``: users outside them do not see the field (``fields_get``)
    selection: tuple[tuple[str, str], ...] | None = None      # a Selection's values, when written as a literal
    selection_add: tuple[tuple[str, str], ...] | None = None  # an extension's ``selection_add`` (literal pairs)

    @property
    def relational(self) -> bool:
        return self.type in RELATIONAL

    def describe(self) -> str:
        """``Many2one → res.partner``, ``Char related partner_id.name``, ``Float computed by _compute_x``."""
        bits = [self.type]
        if self.comodel:
            bits.append(f"→ {self.comodel}")
        if self.inverse_name:
            bits.append(f"({self.inverse_name})")
        if self.related:
            bits.append(f"related {self.related}")
        if self.compute:
            bits.append(f"computed by {self.compute}")
        if self.inverse:
            bits.append(f"inverse {self.inverse}")
        if self.delegate:
            bits.append("delegate")
        return " ".join(bits)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"name": self.name, "type": self.type, "line": self.line}
        for key in ("comodel", "inverse_name", "related", "compute", "inverse", "string"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        if self.delegate:
            data["delegate"] = True
        if self.groups is not None:
            data["groups"] = self.groups
        for key in ("selection", "selection_add"):
            value = getattr(self, key)
            if value is not None:
                data[key] = [list(pair) for pair in value]
        return data


@dataclass(frozen=True)
class ModelDecl:
    """One model class of one file."""

    class_name: str
    module: str                      # the addon's technical name
    path: str                        # the file, relative to the scanned root, with '/'
    line: int                        # 1-based, the class's name
    column: int
    kind: str                        # model, transient, abstract
    name: str | None                 # the model it defines or extends (None: cannot be told statically)
    defines: bool                    # True: a new model (_name); False: an extension
    inherit: tuple[str, ...] = ()
    inherits: tuple[tuple[str, str], ...] = ()  # (comodel, field)
    description: str | None = None
    fields: tuple[FieldDecl, ...] = ()
    dynamic: tuple[str, ...] = ()    # attributes whose value is not a literal: "_name", "_inherit"...

    @property
    def parents(self) -> tuple[str, ...]:
        """The ``_inherit`` names other than the model itself: what it copies fields and methods from."""
        return tuple(n for n in self.inherit if n != self.name)

    @property
    def where(self) -> str:
        return f"{self.path}:{self.line}"

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"class": self.class_name, "module": self.module, "path": self.path,
                                   "line": self.line, "kind": self.kind, "model": self.name, "defines": self.defines}
        if self.inherit:
            data["inherit"] = list(self.inherit)
        if self.inherits:
            data["inherits"] = {c: f for c, f in self.inherits}
        if self.description is not None:
            data["description"] = self.description
        if self.dynamic:
            data["dynamic"] = list(self.dynamic)
        data["fields"] = [f.to_dict() for f in self.fields]
        return data


# ---------------------------------------------------------------- reading one file
def _base_kind(base: ast.expr) -> str | None:
    name = base.attr if isinstance(base, ast.Attribute) else base.id if isinstance(base, ast.Name) else None
    return MODEL_BASES.get(name or "")


def _literal(node: ast.expr) -> object:
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return _DYNAMIC


_DYNAMIC = object()


def _text(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _pairs(node: ast.expr | None) -> tuple[tuple[str, str], ...] | None:
    """``[('draft', 'Draft'), ...]`` written as a literal: its pairs; None for anything else (a method, a name,
    a list built at import time)."""
    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    pairs: list[tuple[str, str]] = []
    for item in node.elts:
        if not isinstance(item, (ast.List, ast.Tuple)) or not item.elts:
            return None
        key = _text(item.elts[0])
        label = _text(item.elts[1]) if len(item.elts) > 1 else None
        if key is None:
            return None
        pairs.append((key, label if label is not None else key))
    return tuple(pairs)


def _method(node: ast.expr | None) -> str | None:
    """A ``compute=`` / ``inverse=`` value: a method's name, written as a string or as the method itself."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Lambda):
        return "<lambda>"
    return None


def _field_type(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "fields":
        name = func.attr
    elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Attribute) and func.value.attr == "fields":
        name = func.attr  # odoo.fields.Char
    else:
        return None
    return name if name[:1].isupper() else None


class _Columns:
    """Character columns from ``ast``'s UTF-8 byte offsets (they differ only on lines with non-ASCII text)."""

    def __init__(self, text: str) -> None:
        self.lines = text.splitlines()

    def __call__(self, line: int, offset: int) -> int:
        if 0 < line <= len(self.lines):
            source = self.lines[line - 1]
            if not source.isascii():
                return len(source.encode("utf-8")[:offset].decode("utf-8", "ignore"))
        return offset


def _field(target: ast.Name, call: ast.Call, kind: str, columns: _Columns) -> FieldDecl:
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    args = call.args
    comodel = inverse_name = string = None
    selection = selection_add = None
    if kind in RELATIONAL:
        comodel = _text(kw.get("comodel_name")) or (_text(args[0]) if args else None)
        if kind == "One2many":
            inverse_name = _text(kw.get("inverse_name")) or (_text(args[1]) if len(args) > 1 else None)
        at = STRING_AT[kind]
        string = _text(kw.get("string")) or (_text(args[at]) if len(args) > at else None)
    elif kind in ("Reference", "Many2oneReference", "Selection"):
        string = _text(kw.get("string")) or (_text(args[1]) if len(args) > 1 else None)
        if kind == "Selection":
            selection = _pairs(kw.get("selection") if "selection" in kw else (args[0] if args else None))
            selection_add = _pairs(kw.get("selection_add"))
    else:
        string = _text(kw.get("string")) or (_text(args[0]) if args else None)
    delegate = isinstance(kw.get("delegate"), ast.Constant) and kw["delegate"].value is True
    return FieldDecl(target.id, kind, target.lineno, columns(target.lineno, target.col_offset), comodel,
                     inverse_name, _text(kw.get("related")), _method(kw.get("compute")),
                     _method(kw.get("inverse")), string, delegate, _text(kw.get("groups")), selection, selection_add)


def _names(value: object) -> tuple[str, ...] | None:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
        return tuple(value)
    return None


def _assignments(node: ast.ClassDef) -> Iterator[tuple[ast.Name, ast.expr]]:
    """The class body's ``name = value`` (``_name = _description = 'x'`` gives both)."""
    for stmt in node.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    yield target, stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            yield stmt.target, stmt.value


def _declares_model(node: ast.ClassDef) -> bool:
    return any(t.id in ("_name", "_inherit") for t, _v in _assignments(node))


def _model(node: ast.ClassDef, kind: str, module: str, path: str, columns: _Columns) -> ModelDecl:
    attrs: dict[str, object] = {}
    dynamic: list[str] = []
    fields_: list[FieldDecl] = []
    for target, value in _assignments(node):
        if target.id in ("_name", "_inherit", "_inherits", "_description", "_auto", "_abstract", "_transient",
                         "_register"):
            literal = _literal(value)
            if literal is _DYNAMIC:
                dynamic.append(target.id)
            else:
                attrs[target.id] = literal
        elif isinstance(value, ast.Call):
            type_ = _field_type(value)
            if type_ is not None:
                fields_.append(_field(target, value, type_, columns))
    name = attrs.get("_name") if isinstance(attrs.get("_name"), str) else None
    inherit = _names(attrs.get("_inherit")) or ()
    if "_inherit" in attrs and not inherit and attrs["_inherit"] not in ((), [], None):
        dynamic.append("_inherit")
    inherits_value = attrs.get("_inherits")
    inherits = tuple(sorted((str(k), str(v)) for k, v in inherits_value.items())) \
        if isinstance(inherits_value, dict) else ()
    if attrs.get("_transient") is True:
        kind = "transient"
    elif attrs.get("_abstract") is True:
        kind = "abstract"
    if name is None and inherit:
        model, defines = inherit[0], False
    else:
        model, defines = name, name is not None and name not in inherit
    description = attrs.get("_description") if isinstance(attrs.get("_description"), str) else None
    return ModelDecl(node.name, module, path, node.lineno, columns(node.lineno, node.col_offset + len("class ")), kind, model,
                     defines, inherit, inherits, description, tuple(fields_), tuple(dynamic))


def declarations(text: str, module: str, path: str) -> tuple[list[ModelDecl], str | None]:
    """The model classes of a Python file, and its syntax error (then no classes) if it has one."""
    try:
        tree = ast.parse(text, path)
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        return [], f"{path}:{line}: {getattr(exc, 'msg', exc)}" if line else f"{path}: {exc}"
    columns = _Columns(text)
    found: list[ModelDecl] = []
    classes: dict[str, str] = {}  # the model classes of this file so far, and their kinds
    stack: list[ast.AST] = list(tree.body)
    while stack:  # module level, and classes nested in an if or a try (not in functions: run-time models)
        node = stack.pop(0)
        if isinstance(node, ast.ClassDef):
            kinds = [k for k in (_base_kind(b) for b in node.bases) if k is not None]
            # a Python subclass of a model class of this file, or of an imported one that names a model
            kinds += [classes[b.id] for b in node.bases if isinstance(b, ast.Name) and b.id in classes]
            if not kinds and node.bases and _declares_model(node):
                kinds = ["model"]
            if kinds:
                classes[node.name] = kinds[0]
                found.append(_model(node, kinds[0], module, path, columns))
        elif isinstance(node, (ast.If, ast.Try)):
            stack[:0] = [*node.body, *getattr(node, "orelse", []), *getattr(node, "finalbody", []),
                         *(s for h in getattr(node, "handlers", []) for s in h.body)]
    return found, None


# ---------------------------------------------------------------- the index
class Why(enum.Enum):
    """What a static reading could not settle. The value is stable: it appears in ``--json`` output."""

    UNDEFINED_MODEL = "undefined_model"        # extended, but no scanned addon defines it
    UNDEFINED_PARENT = "undefined_parent"      # an _inherit parent no scanned addon defines
    UNDEFINED_COMODEL = "undefined_comodel"    # a relational field's comodel no scanned addon defines
    UNDEFINED_DELEGATE = "undefined_delegate"  # an _inherits target no scanned addon defines
    DYNAMIC = "dynamic"                        # _name or _inherit computed when the module is imported
    NO_NAME = "no_name"                        # a model class with neither _name nor _inherit


@dataclass(frozen=True)
class Unresolved:
    why: Why
    name: str            # the model named, or the class
    module: str
    path: str
    line: int
    detail: str = ""     # the field, the class

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"why": self.why.value, "name": self.name, "module": self.module,
                                   "path": self.path, "line": self.line}
        if self.detail:
            data["detail"] = self.detail
        return data


@dataclass(frozen=True)
class FieldEntry:
    """A field's declaration in one class: the model's field is the last entry in load order."""

    field: FieldDecl
    decl: ModelDecl


@dataclass
class Model:
    name: str
    declarations: list[ModelDecl] = field(default_factory=list)  # in load order: the definition first

    @property
    def definition(self) -> ModelDecl | None:
        return next((d for d in self.declarations if d.defines), None)

    @property
    def extensions(self) -> list[ModelDecl]:
        first = self.definition
        return [d for d in self.declarations if d is not first]

    @property
    def defined(self) -> bool:
        return self.definition is not None

    @property
    def module(self) -> str:
        """The addon that defines it (or, when none scanned does, the first that extends it)."""
        decl = self.definition or (self.declarations[0] if self.declarations else None)
        return decl.module if decl is not None else ""

    @property
    def kind(self) -> str:
        decl = self.definition or (self.declarations[0] if self.declarations else None)
        return decl.kind if decl is not None else "model"

    @property
    def description(self) -> str | None:
        found = [d.description for d in self.declarations if d.description]
        return found[-1] if found else None

    @property
    def parents(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for decl in self.declarations:
            for parent in decl.parents:
                seen.setdefault(parent)
        return tuple(seen)

    @property
    def inherits(self) -> tuple[tuple[str, str], ...]:
        seen: dict[tuple[str, str], None] = {}
        for decl in self.declarations:
            for pair in decl.inherits:
                seen.setdefault(pair)
        return tuple(seen)

    def field_entries(self) -> dict[str, list[FieldEntry]]:
        """Each field's declarations in this model's own classes, in load order (the last one counts)."""
        found: dict[str, list[FieldEntry]] = {}
        for decl in self.declarations:
            for f in decl.fields:
                found.setdefault(f.name, []).append(FieldEntry(f, decl))
        return found

    def fields(self) -> list[FieldEntry]:
        """The fields as Odoo would have them from these classes: one per name, the last declaration's,
        sorted by name (fields copied from parents are not included: see ``ModelIndex.inherited_fields``)."""
        return [entries[-1] for _name, entries in sorted(self.field_entries().items())]


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    label: str      # the field, or "_inherits" / "_inherit"
    kind: str       # many2one, one2many, many2many, inherits, inherit
    incoming: bool = False  # drawn from target's side: a field of ``source`` points to the model asked about
    path: str = ""
    line: int = 0

    def to_dict(self) -> dict[str, object]:
        return {"source": self.source, "target": self.target, "label": self.label, "kind": self.kind,
                "incoming": self.incoming, "path": self.path, "line": self.line}


@dataclass(frozen=True)
class Graph:
    center: str
    depth: int
    nodes: tuple[str, ...]
    edges: tuple[Edge, ...]
    truncated: bool = False
    undefined: tuple[str, ...] = ()  # nodes no scanned addon defines

    def to_dict(self) -> dict[str, object]:
        return {"center": self.center, "depth": self.depth, "nodes": list(self.nodes),
                "edges": [e.to_dict() for e in self.edges], "truncated": self.truncated,
                "undefined": list(self.undefined)}


class ModelIndex:
    """Every model of the scanned addons, their extenders, and what could not be resolved."""

    def __init__(self, models: dict[str, Model], unresolved: list[Unresolved], modules: Sequence[str],
                 errors: Sequence[str] = (), truncated: bool = False) -> None:
        self.models = models
        self.unresolved = unresolved
        self.modules = list(modules)        # the addons scanned, in load order
        self.errors = list(errors)          # Python files that could not be read or parsed
        self.truncated = truncated
        self._incoming: dict[str, list[tuple[str, FieldEntry]]] = {}
        for model in models.values():
            for entry in model.fields():
                if entry.field.comodel:
                    self._incoming.setdefault(entry.field.comodel, []).append((model.name, entry))

    @classmethod
    def build(cls, decls: Iterable[ModelDecl], order: Sequence[str] = (), errors: Sequence[str] = (),
              truncated: bool = False) -> ModelIndex:
        rank = {m: i for i, m in enumerate(order)}
        listed = sorted(decls, key=lambda d: (rank.get(d.module, len(rank)), d.module, d.path, d.line))
        models: dict[str, Model] = {}
        unresolved: list[Unresolved] = []
        for decl in listed:
            if decl.name is None:
                why = Why.DYNAMIC if decl.dynamic else Why.NO_NAME
                unresolved.append(Unresolved(why, decl.class_name, decl.module, decl.path, decl.line,
                                             ", ".join(decl.dynamic)))
                continue
            model = models.setdefault(decl.name, Model(decl.name))
            if decl.defines and model.definition is not None:
                # a second _name without _inherit of it: Odoo adds it to the model as one more class
                decl = ModelDecl(decl.class_name, decl.module, decl.path, decl.line, decl.column, decl.kind,
                                 decl.name, False, decl.inherit, decl.inherits, decl.description, decl.fields,
                                 decl.dynamic)
            model.declarations.append(decl)
        # the definition first, then the extensions in load order
        for model in models.values():
            model.declarations.sort(key=lambda d: not d.defines)
        for model in models.values():
            if not model.defined:
                first = model.declarations[0]
                unresolved.append(Unresolved(Why.UNDEFINED_MODEL, model.name, first.module, first.path, first.line,
                                             first.class_name))
            for decl in model.declarations:
                for parent in decl.parents:
                    if parent not in models or not models[parent].defined:
                        unresolved.append(Unresolved(Why.UNDEFINED_PARENT, parent, decl.module, decl.path,
                                                     decl.line, f"{decl.class_name} ({model.name})"))
                for comodel, via in decl.inherits:
                    if comodel not in models or not models[comodel].defined:
                        unresolved.append(Unresolved(Why.UNDEFINED_DELEGATE, comodel, decl.module, decl.path,
                                                     decl.line, f"{model.name}.{via}"))
                for f in decl.fields:
                    if f.comodel and (f.comodel not in models or not models[f.comodel].defined):
                        unresolved.append(Unresolved(Why.UNDEFINED_COMODEL, f.comodel, decl.module, decl.path,
                                                     f.line, f"{model.name}.{f.name}"))
        unresolved.sort(key=lambda u: (u.why.value, u.name, u.module, u.path, u.line))
        return cls(models, unresolved, order, errors, truncated)

    # ------------------------------------------------------------ queries
    def get(self, name: str) -> Model | None:
        return self.models.get(name)

    def names(self) -> list[str]:
        return sorted(self.models)

    def by_module(self) -> dict[str, tuple[list[Model], list[Model]]]:
        """Each module's models: those it defines, those it extends (each sorted by name); modules by name
        (``modules`` keeps the load order)."""
        found: dict[str, tuple[list[Model], list[Model]]] = {}
        for model in sorted(self.models.values(), key=lambda m: m.name):
            for decl in model.declarations:
                defined, extended = found.setdefault(decl.module, ([], []))
                target = defined if decl.defines else extended
                if model not in target and not (target is extended and model in defined):
                    target.append(model)
        return dict(sorted(found.items()))

    def extenders(self, name: str) -> list[ModelDecl]:
        model = self.models.get(name)
        return model.extensions if model is not None else []

    def children(self, name: str) -> list[str]:
        """The models that copy ``name`` as a parent (``_inherit`` without being it): its users as a mixin."""
        return sorted(m.name for m in self.models.values() if name in m.parents)

    def inherited_fields(self, name: str, limit: int = 20) -> list[tuple[str, FieldEntry]]:
        """The fields ``name`` copies from its parents (and theirs, ``limit`` models at most), as
        (parent, field); a field the model declares itself is not repeated."""
        model = self.models.get(name)
        if model is None:
            return []
        own = {e.field.name for e in model.fields()}
        found: list[tuple[str, FieldEntry]] = []
        seen = {name}
        queue = list(model.parents)
        while queue and len(seen) <= limit:
            parent = queue.pop(0)
            if parent in seen:
                continue
            seen.add(parent)
            other = self.models.get(parent)
            if other is None:
                continue
            for entry in other.fields():
                if entry.field.name not in own:
                    own.add(entry.field.name)
                    found.append((parent, entry))
            queue.extend(other.parents)
        return found

    def edges_from(self, name: str, incoming: bool = False, limit: int = 200) -> list[Edge]:
        """The relations of ``name``: its relational fields, ``_inherits`` and parents; with ``incoming``,
        also the relational fields of other models that point to it. At most ``limit``."""
        model = self.models.get(name)
        edges: list[Edge] = []
        if model is not None:
            for comodel, via in model.inherits:
                decl = next(d for d in model.declarations if (comodel, via) in d.inherits)
                edges.append(Edge(name, comodel, via, "inherits", path=decl.path, line=decl.line))
            for parent in model.parents:
                decl = next(d for d in model.declarations if parent in d.parents)
                edges.append(Edge(name, parent, "_inherit", "inherit", path=decl.path, line=decl.line))
            for entry in model.fields():
                f = entry.field
                if f.comodel:
                    edges.append(Edge(name, f.comodel, f.name, RELATIONAL.get(f.type, f.type.lower()),
                                      path=entry.decl.path, line=f.line))
        if incoming:
            for source, entry in sorted(self._incoming.get(name, []), key=lambda p: (p[0], p[1].field.name)):
                f = entry.field
                edges.append(Edge(source, name, f.name, RELATIONAL.get(f.type, f.type.lower()), incoming=True,
                                  path=entry.decl.path, line=f.line))
        return edges[:limit]

    def neighbourhood(self, name: str, depth: int = 1, incoming: bool = False, max_nodes: int = 60,
                      max_edges: int = 40) -> Graph:
        """The models at most ``depth`` (1..2) relations from ``name``, ``max_nodes`` in all and ``max_edges``
        per model: a bounded view, never the whole graph."""
        depth = max(1, min(MAX_DEPTH, depth))
        nodes: dict[str, None] = {name: None}
        edges: list[Edge] = []
        truncated = False
        frontier = [name]
        for _step in range(depth):
            following: list[str] = []
            for here in frontier:
                found = self.edges_from(here, incoming, limit=max_edges + 1)
                if len(found) > max_edges:
                    truncated = True
                    found = found[:max_edges]
                for edge in found:
                    other = edge.source if edge.incoming else edge.target
                    if other not in nodes:
                        if len(nodes) >= max_nodes:
                            truncated = True
                            continue
                        nodes[other] = None
                        following.append(other)
                    edges.append(edge)
            frontier = following
        undefined = tuple(n for n in nodes if n not in self.models or not self.models[n].defined)
        return Graph(name, depth, tuple(nodes), tuple(edges), truncated, undefined)

    def to_dict(self) -> dict[str, object]:
        return {"schema": SCHEMA, "modules": self.modules, "truncated": self.truncated,
                "models": [model_dict(self, m) for m in self.names()],
                "unresolved": [u.to_dict() for u in self.unresolved], "errors": self.errors}


def model_dict(index: ModelIndex, name: str) -> dict[str, object]:
    model = index.models[name]
    definition = model.definition
    return {"name": name, "kind": model.kind, "description": model.description, "module": model.module,
            "defined": definition is not None,
            "definition": f"{definition.path}:{definition.line}" if definition is not None else None,
            "parents": list(model.parents), "inherits": {c: f for c, f in model.inherits},
            "extended_by": [{"module": d.module, "path": d.path, "line": d.line, "class": d.class_name}
                            for d in model.extensions],
            "fields": [dict(e.field.to_dict(), module=e.decl.module, path=e.decl.path) for e in model.fields()]}


# ---------------------------------------------------------------- text
def relation_lines(index: ModelIndex, graph: Graph) -> list[str]:
    """The neighbourhood as a tree of text: each model's relations below it; a model already unfolded once is
    named again, ``(above)``, but not unfolded."""
    by_source: dict[str, list[Edge]] = {}
    for edge in graph.edges:
        by_source.setdefault(edge.target if edge.incoming else edge.source, []).append(edge)
    lines = [_node_text(index, graph.center)]
    drawn = {graph.center}

    def walk(here: str, prefix: str, level: int) -> None:
        edges = by_source.get(here, [])
        for i, edge in enumerate(edges):
            last = i == len(edges) - 1
            other = edge.source if edge.incoming else edge.target
            arrow = f"← {other}.{edge.label}" if edge.incoming else f"{edge.label} → {other}"
            again = other in drawn or level >= graph.depth
            more = " (above)" if other in drawn and by_source.get(other) else ""
            lines.append(f"{prefix}{'└─ ' if last else '├─ '}{arrow}  [{edge.kind}]"
                         f"{'' if other in index.models and index.models[other].defined else ' (not defined here)'}"
                         f"{more}")
            if not again:
                drawn.add(other)
                walk(other, prefix + ("   " if last else "│  "), level + 1)

    walk(graph.center, "", 1)
    if graph.truncated:
        lines.append("(more relations: the view is bounded)")
    return lines


def _node_text(index: ModelIndex, name: str) -> str:
    model = index.models.get(name)
    if model is None:
        return f"{name} (not in the scanned addons)"
    described = f"  {model.description}" if model.description else ""
    return f"{name} [{model.kind}, {model.module}]{described}"


def model_lines(index: ModelIndex, name: str, depth: int = 1, incoming: bool = False) -> list[str]:
    """One model as text, for ``turbodoo models PATH MODEL``."""
    model = index.models[name]
    definition = model.definition
    lines = [_node_text(index, name)]
    lines.append(f"defined in {definition.module} at {definition.where}" if definition is not None
                 else "not defined in the scanned addons (only extended)")
    if model.parents:
        lines.append("inherits from: " + ", ".join(model.parents))
    if model.inherits:
        lines.append("delegates to: " + ", ".join(f"{c} ({f})" for c, f in model.inherits))
    if model.extensions:
        lines.append(f"extended by ({len(model.extensions)}):")
        lines.extend(f"  {d.module:<24} {d.where}" for d in model.extensions)
    entries = model.fields()
    lines.append(f"fields ({len(entries)}):")
    width = max((len(e.field.name) for e in entries), default=0)
    for entry in entries:
        lines.append(f"  {entry.field.name:<{width}}  {entry.field.describe()}  [{entry.decl.module}] "
                     f"{entry.decl.path}:{entry.field.line}")
    inherited = index.inherited_fields(name)
    if inherited:
        lines.append(f"from parents ({len(inherited)}): " + ", ".join(f"{e.field.name} ({p})" for p, e in inherited))
    lines.append("relations:")
    lines.extend("  " + line for line in relation_lines(index, index.neighbourhood(name, depth, incoming)))
    return lines


def index_lines(index: ModelIndex) -> list[str]:
    """Every model, by module, for ``turbodoo models PATH``."""
    lines = []
    for module, (defined, extended) in index.by_module().items():
        lines.append(f"{module}:")
        for model in defined:
            lines.append(f"  {model.name:<40} {model.kind:<9} {model.description or ''}".rstrip())
        for model in extended:
            lines.append(f"  {model.name:<40} extends")
    by_why: dict[Why, int] = {}
    for item in index.unresolved:
        by_why[item.why] = by_why.get(item.why, 0) + 1
    defined_count = sum(1 for m in index.models.values() if m.defined)
    lines.append(f"{defined_count} models defined, {len(index.models) - defined_count} only extended, "
                 f"in {len(index.by_module())} modules")
    if by_why:
        lines.append("unresolved: " + ", ".join(f"{n} {w.value}" for w, n in sorted(by_why.items(),
                                                                                   key=lambda kv: kv[0].value)))
    if index.errors:
        lines.append(f"{len(index.errors)} files could not be read")
    if index.truncated:
        lines.append("(partial: a bound was reached)")
    return lines
