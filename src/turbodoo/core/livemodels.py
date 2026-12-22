# SPDX-License-Identifier: GPL-3.0-or-later
"""Odoo models as a running instance reports them, and how they compare with the source (#36).

Standard library only. ``turbodoo.services.livemodels`` reads the rows through an instance's JSON-2 route
(``ir.model``, ``fields_get`` per model, ``ir.model.fields`` and ``ir.module.module`` where readable) and
hands them here:

- ``LiveModel`` and ``LiveField``: one row of ``ir.model`` and one field of ``fields_get``, with the
  installed modules that own them (Odoo's computed ``modules``: the modules whose XML ids name it), when
  the key's user may read them.
- ``LiveIndex``: the models of one instance, as seen by the user of one route, and the fields read so far
  (``LiveFields``, one model at a time: never all of them at once).
- ``compare_models(index, live)`` and ``compare_fields(index, name, fields)``: the static index of the
  open folder against the instance. Each model and field is ``BOTH``, ``SOURCE_ONLY`` (its module is not
  installed, or not upgraded), ``INSTANCE_ONLY`` (an addon outside the folder defines it), ``DENIED`` (the
  instance would not say: an access error, or a field restricted to groups the key's user lacks) or
  ``UNKNOWN`` (not read yet, or beyond a bound). Denied is never reported as missing.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from turbodoo.core.models import FieldDecl, ModelIndex

# Fields every model has, added by Odoo itself: never "only in the instance".
AUTOMATIC = frozenset({"id", "display_name", "create_uid", "create_date", "write_uid", "write_date"})
RELATIONAL = frozenset({"many2one", "one2many", "many2many"})
NO_MODULE = ""


class Presence(enum.Enum):
    BOTH = "both"
    SOURCE_ONLY = "source_only"      # in the folder, not in the instance
    INSTANCE_ONLY = "instance_only"  # in the instance, not in the folder
    DENIED = "denied"                # the instance would not say, to this user
    UNKNOWN = "unknown"              # not read (yet), or beyond a bound


class Status(enum.Enum):
    """What came of reading one model's fields."""

    LOADED = "loaded"
    DENIED = "denied"    # fields_get refused (an access error)
    MISSING = "missing"  # the instance has no such model
    FAILED = "failed"    # the network, the server: nothing is known


def _modules(value: object) -> tuple[str, ...] | None:
    """Odoo's ``modules`` (``"base, mail"``) as a tuple; None when it was not read."""
    if not isinstance(value, str):
        return None
    return tuple(m.strip() for m in value.split(",") if m.strip())


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _selection(value: object) -> tuple[tuple[str | int, str], ...] | None:
    """``fields_get``'s ``selection``: ``[[value, label], ...]``; None when it is not that shape."""
    if not isinstance(value, (list, tuple)):
        return None
    pairs: list[tuple[str | int, str]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None
        key, label = item
        if isinstance(key, bool) or not isinstance(key, (str, int)):
            return None
        pairs.append((key, label if isinstance(label, str) else str(key)))
    return tuple(pairs)


def snake(type_name: str) -> str:
    """``Many2oneReference`` -> ``many2one_reference``: a declared type as ``fields_get`` names it."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", type_name).lower()


@dataclass(frozen=True)
class LiveModel:
    name: str
    description: str | None = None
    state: str | None = None                     # base, manual (a custom model)
    transient: bool = False
    abstract: bool = False
    modules: tuple[str, ...] | None = None       # None: not readable

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> LiveModel | None:
        name = row.get("model")
        if not isinstance(name, str) or not name:
            return None
        return cls(name, _text(row.get("name")), _text(row.get("state")), row.get("transient") is True,
                   row.get("abstract") is True, _modules(row.get("modules")))

    @property
    def kind(self) -> str:
        return "transient" if self.transient else "abstract" if self.abstract else "model"


@dataclass(frozen=True)
class LiveField:
    name: str
    type: str
    string: str | None = None
    relation: str | None = None
    required: bool = False
    readonly: bool = False
    store: bool = True
    modules: tuple[str, ...] | None = None  # from ir.model.fields, where readable
    selection: tuple[tuple[str | int, str], ...] | None = None  # a selection's values, as fields_get gives them

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> LiveField | None:
        name, kind = row.get("name"), row.get("type")
        if not isinstance(name, str) or not isinstance(kind, str):
            return None
        return cls(name, kind, _text(row.get("string")), _text(row.get("relation")), row.get("required") is True,
                   row.get("readonly") is True, row.get("store") is not False,
                   selection=_selection(row.get("selection")) if kind == "selection" else None)

    @property
    def relational(self) -> bool:
        return self.type in RELATIONAL

    def describe(self) -> str:
        bits = [self.type]
        if self.relation:
            bits.append(f"→ {self.relation}")
        if not self.store:
            bits.append("not stored")
        return " ".join(bits)


@dataclass(frozen=True)
class LiveFields:
    """One model's fields as the instance gave them, or why not."""

    model: str
    status: Status
    fields: Mapping[str, LiveField] = field(default_factory=dict)
    message: str = ""
    truncated: bool = False
    owners: bool = False  # the fields' modules were read (ir.model.fields)


@dataclass
class LiveIndex:
    """The models of one instance, for the user of one route; fields are added as they are read."""

    instance: str
    route: str
    models: dict[str, LiveModel]
    total: int | None = None
    truncated: bool = False
    user_id: int | None = None
    module_states: dict[str, str] | None = None  # ir.module.module: name -> state; None when not readable
    fields: dict[str, LiveFields] = field(default_factory=dict)

    @classmethod
    def from_rows(cls, instance: str, route: str, rows: Iterable[Mapping[str, object]], **kw) -> LiveIndex:
        models = {}
        for row in rows:
            model = LiveModel.from_row(row)
            if model is not None:
                models[model.name] = model
        return cls(instance, route, dict(sorted(models.items())), **kw)

    @property
    def owners_known(self) -> bool:
        return any(m.modules is not None for m in self.models.values())

    def by_module(self) -> dict[str, list[LiveModel]]:
        """Each owning module's models, by module name; models without one under ``NO_MODULE``."""
        found: dict[str, list[LiveModel]] = {}
        for model in self.models.values():
            for module in model.modules or (NO_MODULE,):
                found.setdefault(module, []).append(model)
        return dict(sorted(found.items()))

    def module_state(self, module: str) -> str | None:
        """installed, uninstalled, to upgrade...: from ir.module.module, else from the models' owners."""
        if self.module_states is not None:
            return self.module_states.get(module, "unknown")
        if self.owners_known and not self.truncated:
            # ``modules`` lists installed modules only: one that owns no model here is not installed
            return "installed" if any(module in (m.modules or ()) for m in self.models.values()) else None
        return None


# ---------------------------------------------------------------- comparison
def module_reason(live: LiveIndex | None, module: str) -> str:
    """Why a declaration of ``module`` is not in the instance, as far as the instance says."""
    state = live.module_state(module) if live is not None else None
    if state in ("uninstalled", "uninstallable", "unknown"):
        return f"module {module} is not installed" if state != "unknown" else f"module {module} is not on the server"
    if state in ("to install",):
        return f"module {module} is to be installed"
    if state in ("installed", "to upgrade"):
        return f"module {module} is installed: upgrade it"
    return f"module {module}: not installed, or not upgraded"


@dataclass(frozen=True)
class ModelDiff:
    name: str
    presence: Presence
    reason: str = ""


@dataclass(frozen=True)
class Comparison:
    models: dict[str, ModelDiff]
    denied: bool = False     # the instance would not list its models
    truncated: bool = False  # the instance has more models than were read

    def presence(self, name: str) -> Presence:
        found = self.models.get(name)
        return found.presence if found is not None else Presence.UNKNOWN

    def names(self, presence: Presence) -> list[str]:
        return sorted(n for n, d in self.models.items() if d.presence is presence)

    def counts(self) -> dict[Presence, int]:
        counted = {p: 0 for p in Presence}
        for diff in self.models.values():
            counted[diff.presence] += 1
        return counted


def compare_models(index: ModelIndex, live: LiveIndex | None, *, denied: bool = False) -> Comparison:
    """The folder's models against the instance's: ``live`` None and ``denied`` when it refused the list."""
    found: dict[str, ModelDiff] = {}
    if live is None:
        state = Presence.DENIED if denied else Presence.UNKNOWN
        why = "the instance refused to list its models" if denied else "the instance's models were not read"
        return Comparison({n: ModelDiff(n, state, why) for n in index.names()}, denied, False)
    for name in index.names():
        model = index.models[name]
        if name in live.models:
            found[name] = ModelDiff(name, Presence.BOTH)
        elif live.truncated:
            found[name] = ModelDiff(name, Presence.UNKNOWN, "beyond the models read from the instance")
        else:
            found[name] = ModelDiff(name, Presence.SOURCE_ONLY, module_reason(live, model.module))
    for name, model in live.models.items():
        if name not in found:
            owners = ", ".join(model.modules or ()) or "?"
            found[name] = ModelDiff(name, Presence.INSTANCE_ONLY, f"defined outside the folder ({owners})")
    return Comparison(dict(sorted(found.items())), False, live.truncated)


@dataclass(frozen=True)
class SourceField:
    decl: FieldDecl
    module: str     # the addon that declares it (the last declaration, in load order)
    origin: str     # "" (the model's own), "parent X" or "delegated X"


@dataclass(frozen=True)
class FieldDiff:
    name: str
    presence: Presence
    source: SourceField | None = None
    live: LiveField | None = None
    reason: str = ""
    differs: str = ""  # both have it, but not the same: "type char here, text there"


def source_fields(index: ModelIndex, name: str, limit: int = 40) -> dict[str, SourceField]:
    """The fields the folder gives ``name``: its own, its parents' (``_inherit``) and, as Odoo adds them,
    those of its ``_inherits`` targets."""
    model = index.get(name)
    if model is None:
        return {}
    found = {e.field.name: SourceField(e.field, e.decl.module, "") for e in model.fields()}
    for parent, entry in index.inherited_fields(name, limit):
        found.setdefault(entry.field.name, SourceField(entry.field, entry.decl.module, f"parent {parent}"))
    for comodel, _via in model.inherits:
        target = index.get(comodel)
        if target is None:
            continue
        delegated = [(comodel, e) for e in target.fields()] + index.inherited_fields(comodel, limit)
        for _owner, entry in delegated:
            found.setdefault(entry.field.name, SourceField(entry.field, entry.decl.module, f"delegated {comodel}"))
    return dict(sorted(found.items()))


def _differs(decl: FieldDecl, live: LiveField) -> str:
    here = snake(decl.type)
    if here != live.type:
        return f"type {here} here, {live.type} in the instance"
    if decl.comodel and live.relation and decl.comodel != live.relation:
        return f"comodel {decl.comodel} here, {live.relation} in the instance"
    return ""


def compare_fields(index: ModelIndex | None, name: str, fields: LiveFields | None,
                   live: LiveIndex | None = None) -> list[FieldDiff]:
    """One model's fields, from the folder and from the instance, each with where it is."""
    ours = source_fields(index, name) if index is not None else {}
    if fields is None or fields.status is Status.FAILED:
        why = fields.message if fields is not None else "not read yet"
        return [FieldDiff(n, Presence.UNKNOWN, s, reason=why) for n, s in ours.items()]
    if fields.status is Status.DENIED:
        return [FieldDiff(n, Presence.DENIED, s, reason=fields.message or "fields_get was refused")
                for n, s in ours.items()]
    theirs = fields.fields if fields.status is Status.LOADED else {}
    model = index.get(name) if index is not None else None
    outside = model is None or not model.defined or any(
        index.get(p) is None or not index.get(p).defined for p in model.parents)
    result: list[FieldDiff] = []
    for field_name in sorted(set(ours) | set(theirs)):
        mine, live_field = ours.get(field_name), theirs.get(field_name)
        if mine is not None and live_field is not None:
            result.append(FieldDiff(field_name, Presence.BOTH, mine, live_field, differs=_differs(mine.decl, live_field)))
        elif mine is not None:
            if fields.status is Status.MISSING:
                listed = live is not None and name in live.models
                why = ("ir.model lists the model, but the server did not load it: is its module on the server's "
                       "addons path?") if listed else "the model is not in the instance"
                result.append(FieldDiff(field_name, Presence.SOURCE_ONLY, mine, reason=why))
            elif mine.decl.groups:
                result.append(FieldDiff(field_name, Presence.DENIED, mine, reason=f"restricted to {mine.decl.groups}: "
                                        "hidden from users outside them"))
            elif fields.truncated:
                result.append(FieldDiff(field_name, Presence.UNKNOWN, mine, reason="beyond the fields read"))
            else:
                result.append(FieldDiff(field_name, Presence.SOURCE_ONLY, mine, reason=module_reason(live, mine.module)))
        elif field_name in AUTOMATIC:
            result.append(FieldDiff(field_name, Presence.BOTH, None, live_field, reason="added by Odoo"))
        else:
            owners = ", ".join(live_field.modules or ())
            if owners:
                why = f"defined outside the folder ({owners})"
            elif outside:
                why = "defined outside the folder"
            else:
                why = "not declared in the folder"
            result.append(FieldDiff(field_name, Presence.INSTANCE_ONLY, None, live_field, reason=why))
    return result


MARKS = {Presence.BOTH: "", Presence.SOURCE_ONLY: "only in the source", Presence.INSTANCE_ONLY: "only in the instance",
         Presence.DENIED: "denied", Presence.UNKNOWN: "unknown"}


def comparison_lines(comparison: Comparison) -> list[str]:
    """The comparison for people (and the command line, later): counts, then the differences."""
    counts = comparison.counts()
    lines = [f"{counts[Presence.BOTH]} models in both, {counts[Presence.SOURCE_ONLY]} only in the source, "
             f"{counts[Presence.INSTANCE_ONLY]} only in the instance, {counts[Presence.DENIED]} denied, "
             f"{counts[Presence.UNKNOWN]} unknown"]
    for presence in (Presence.SOURCE_ONLY, Presence.DENIED):
        for name in comparison.names(presence):
            lines.append(f"  {MARKS[presence]}: {name}  ({comparison.models[name].reason})")
    return lines
