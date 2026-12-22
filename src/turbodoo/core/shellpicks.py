# SPDX-License-Identifier: GPL-3.0-or-later
"""The Odoo shell's assistant, first step (docs/architecture/shell-assistant.md): models and fields at hand.

Standard library only, and deterministic: the same choices write the same text. What the picker shows comes from
the folder's source (``turbodoo.core.models``) or from an instance (``turbodoo.core.livemodels``), never from the
shell itself:

- ``PickModel`` and ``PickField``: one model and one field, whichever the source, with what is known of them and
  nothing invented (a field the source does not say is required is not called optional either: it is not said).
- ``folder_models`` / ``folder_fields`` and ``live_models`` / ``live_fields``: the rows of each source.
- ``Insert`` and ``insertion``: what each button of the picker writes at the prompt, as Python text without a line
  break. Names are checked against Odoo's shapes and values are written with ``repr``, so nothing the source or the
  instance says can end the line or add code.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Sequence
from dataclasses import dataclass

from turbodoo.core.livemodels import AUTOMATIC, LiveFields, LiveIndex, snake
from turbodoo.core.models import ModelIndex

MODEL_NAME = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z0-9_]+)*")
FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
RELATIONAL = frozenset({"many2one", "one2many", "many2many"})
INHERITED_LIMIT = 50  # parents followed for a folder's model (mail.thread, its parents...)

# Every model has them: Odoo adds them itself, so the source never declares them.
AUTOMATIC_FIELDS = (
    ("id", "integer", "ID", None), ("display_name", "char", "Display Name", None),
    ("create_uid", "many2one", "Created by", "res.users"), ("create_date", "datetime", "Created on", None),
    ("write_uid", "many2one", "Last Updated by", "res.users"), ("write_date", "datetime", "Last Updated on", None),
)
assert {name for name, *_ in AUTOMATIC_FIELDS} == AUTOMATIC


@dataclass(frozen=True)
class PickModel:
    name: str
    description: str | None = None
    module: str = ""          # the addon that defines it ("" when not known)
    kind: str = "model"       # model, transient, abstract

    def row(self) -> str:
        return f"{self.name:<34} {self.description or ''}"


@dataclass(frozen=True)
class PickField:
    name: str
    type: str                                # as fields_get names it: char, many2one, selection...
    label: str | None = None
    relation: str | None = None              # a relational field's comodel
    required: bool | None = None             # None: the source does not say
    readonly: bool | None = None
    stored: bool | None = None
    computed: str | None = None              # the method, from the source
    related: str | None = None
    selection: tuple[tuple[str | int, str], ...] | None = None
    where: str = ""                          # "addon path:line" (the folder), or the modules (an instance)
    note: str = ""                           # "automatic", "from mail.thread"...

    @property
    def relational(self) -> bool:
        return self.type in RELATIONAL and bool(self.relation)

    def row(self) -> str:
        kind = f"{self.type} → {self.relation}" if self.relation else self.type
        return f"{self.name:<28} {kind:<30} {self.label or ''}"

    def details(self) -> str:
        """One line: what is known of the field, and where it comes from."""
        bits = [self.type + (f" → {self.relation}" if self.relation else "")]
        if self.label:
            bits.append(repr(self.label))
        for flag, word in ((self.required, "required"), (self.readonly, "readonly")):
            if flag:
                bits.append(word)
        if self.stored is False:
            bits.append("not stored")
        if self.computed:
            bits.append(f"computed by {self.computed}")
        if self.related:
            bits.append(f"related {self.related}")
        if self.selection:
            shown = ", ".join(repr(value) for value, _label in self.selection[:8])
            bits.append(f"values {shown}" + (", ..." if len(self.selection) > 8 else ""))
        if self.note:
            bits.append(self.note)
        if self.where:
            bits.append(self.where)
        return " · ".join(bits)


# ---------------------------------------------------------------- the folder's source
def folder_models(index: ModelIndex) -> list[PickModel]:
    """The models the folder's addons define or extend, by name."""
    found = []
    for name in index.names():
        model = index.get(name)
        if model is None or not MODEL_NAME.fullmatch(name):
            continue
        found.append(PickModel(name, model.description, model.module, model.kind))
    return found


def _merged_selection(entries) -> tuple[tuple[str, str], ...] | None:
    """A Selection's values across its declarations in load order: a ``selection`` replaces what came before,
    a ``selection_add`` appends the keys not there yet. None when no declaration writes them as a literal."""
    values: dict[str, str] = {}
    known = False
    for entry in entries:
        f = entry.field
        if f.selection is not None:
            values = dict(f.selection)
            known = True
        if f.selection_add is not None:
            for key, label in f.selection_add:
                values.setdefault(key, label)
            known = True
    return tuple(values.items()) if known else None


def folder_fields(index: ModelIndex, name: str) -> list[PickField] | None:
    """A model's fields as its classes declare them, those it copies from its parents, and Odoo's automatic ones;
    None when the folder does not know the model."""
    model = index.get(name)
    if model is None:
        return None
    found: dict[str, PickField] = {}
    for field_name, entries in sorted(model.field_entries().items()):
        last = entries[-1]
        f, decl = last.field, last.decl

        def latest(attribute: str, entries=entries):
            """An attribute as Odoo merges them: the last declaration that gives it."""
            return next((getattr(e.field, attribute) for e in reversed(entries) if getattr(e.field, attribute)), None)

        found[field_name] = PickField(
            field_name, snake(f.type), latest("string"), latest("comodel"), computed=latest("compute"),
            related=latest("related"), selection=_merged_selection(entries) if f.type == "Selection" else None,
            where=f"{decl.module} {decl.path}:{f.line}")
    for parent, entry in index.inherited_fields(name, limit=INHERITED_LIMIT):
        f, decl = entry.field, entry.decl
        if f.name in found:
            continue
        found[f.name] = PickField(
            f.name, snake(f.type), f.string, f.comodel, computed=f.compute, related=f.related,
            selection=_merged_selection([entry]) if f.type == "Selection" else None,
            where=f"{decl.module} {decl.path}:{f.line}", note=f"from {parent}")
    for field_name, kind, label, relation in AUTOMATIC_FIELDS:
        found.setdefault(field_name, PickField(field_name, kind, label, relation, note="automatic"))
    return [found[n] for n in sorted(found) if FIELD_NAME.fullmatch(n)]


# ---------------------------------------------------------------- an instance
def live_models(index: LiveIndex) -> list[PickModel]:
    found = []
    for name in sorted(index.models):
        model = index.models[name]
        if not MODEL_NAME.fullmatch(name):
            continue
        module = model.modules[0] if model.modules else ""
        found.append(PickModel(name, model.description, module, model.kind))
    return found


def live_fields(fields: LiveFields) -> list[PickField]:
    found = []
    for name in sorted(fields.fields):
        f = fields.fields[name]
        if not FIELD_NAME.fullmatch(name):
            continue
        found.append(PickField(name, f.type, f.string, f.relation, f.required, f.readonly, f.store,
                               selection=f.selection, where=", ".join(f.modules or ()),
                               note="automatic" if name in AUTOMATIC else ""))
    return found


# ---------------------------------------------------------------- what is written
class Insert(enum.Enum):
    NAME = "name"              # the last field: country_id
    PATH = "path"              # the fields from the first model: partner_id.country_id
    MODEL = "model"            # env['sale.order']
    MODEL_NAME = "model_name"  # 'sale.order'
    VALUE = "value"            # a selection's value: 'draft'


class NotWritable(ValueError):
    """The choice cannot be written (a name of an unexpected shape, a value missing)."""


def insertion(what: Insert, model: str, path: Sequence[str] = (), value: str | int | None = None) -> str:
    """The text a button writes at the prompt, for ``model`` (the first one chosen), the fields walked from it
    (``path``) and, for ``Insert.VALUE``, the value. Always one line."""
    if not MODEL_NAME.fullmatch(model):
        raise NotWritable(f"{model!r} is not a model's name")
    for step in path:
        if not FIELD_NAME.fullmatch(step):
            raise NotWritable(f"{step!r} is not a field's name")
    if what is Insert.MODEL:
        return f"env[{model!r}]"
    if what is Insert.MODEL_NAME:
        return repr(model)
    if what is Insert.VALUE:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise NotWritable("choose a value first")
        return repr(value)
    if not path:
        raise NotWritable("choose a field first")
    return path[-1] if what is Insert.NAME else ".".join(path)
