# SPDX-License-Identifier: GPL-3.0-or-later
"""Window > Odoo models from a running instance: its models and, one model at a time, its fields (#36).

Read-only and bounded, through the run's ``turbodoo.services.instances.Inspector`` and so through the
session gate (``InstanceSession.require``): a refused or unknown capability fails closed, an access error
is recorded on that route only, and the next request for the same permission is refused without a call.
Only metadata is read, never a record and never a write:

- ``read_index``: ``ir.model`` in pages of ``MAX_PAGE``, with the installed modules that own each model
  (Odoo 19 and 20's computed ``ir.model.modules``), at most ``LiveBounds.max_models``; then, where the
  key's user may read it, ``ir.module.module`` (each module's state: installed, uninstalled, to upgrade),
  which says why a model of the folder is missing;
- ``read_fields``: one model's ``fields_get`` (type, label, relation, required, readonly, stored), and,
  where readable, its ``ir.model.fields`` rows for the modules that own each field. Called when a model
  is unfolded, never for all models at once.

What the instance refused stays apart from what it lacks: ``read_index`` fails with the access error,
``read_fields`` answers ``Status.DENIED``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from turbodoo.core.capabilities import PermissionKey
from turbodoo.core.instances import RouteKind
from turbodoo.core.livemodels import LiveField, LiveFields, LiveIndex, Status
from turbodoo.core.problems import ErrorCode, Outcome
from turbodoo.core.sessions import OperationSpec
from turbodoo.services.instances import Inspector
from turbodoo.services.routes import MAX_PAGE

# The operations of this feature, declared next to it (docs/architecture/targets-and-capabilities.md, 9.2).
LIVE_MODELS = OperationSpec("models.live", routes=(RouteKind.JSON2,), permission=PermissionKey("ir.model", "search_read"))
# one model's ir.model.fields rows: the permission is on ir.model.fields (Settings rights), not on the model
FIELD_MODULES = OperationSpec("models.live.field_modules", routes=(RouteKind.JSON2,),
                              permission=PermissionKey("ir.model.fields", "search_read"))


@dataclass(frozen=True)
class LiveBounds:
    max_models: int = 10_000   # ir.model rows (Odoo with every community addon: some 1,500)
    max_fields: int = 2_000    # one model's fields
    max_modules: int = 3_000   # ir.module.module rows
    page: int = MAX_PAGE


def json2_instances(inspector: Inspector) -> list[str]:
    """The workspace's instances with a JSON-2 route, the only kind that lists models (in their order)."""
    return [name for name, instance in inspector.opened.workspace.instances.items()
            if any(r.kind is RouteKind.JSON2 for r in instance.routes)]


async def read_index(inspector: Inspector, name: str, route: str | None = None,
                     bounds: LiveBounds = LiveBounds()) -> Outcome[LiveIndex]:
    """The instance's models, page by page, at most ``bounds.max_models``; the module states where readable."""
    rows: list = []
    offset: int | None = 0
    total = None
    listing = None
    while offset is not None and len(rows) < bounds.max_models:
        size = min(bounds.page, bounds.max_models - len(rows))
        outcome = await inspector.catalogue(name, LIVE_MODELS, route, offset, size)
        if not outcome.ok:
            return Outcome.failure(*outcome.problems)
        listing = outcome.value
        route = listing.route  # every page through the route the gate chose first
        rows.extend(listing.page.items)
        total = listing.page.total
        offset = listing.page.next_offset
    states = await _module_states(inspector, name, route, bounds)
    return Outcome.success(LiveIndex.from_rows(name, route or "", rows, total=total, truncated=offset is not None,
                                               user_id=listing.user_id if listing else None, module_states=states))


async def _module_states(inspector: Inspector, name: str, route: str | None,
                         bounds: LiveBounds) -> dict[str, str] | None:
    """Each module's state, or None when they cannot all be read (refused, or more than the bound)."""
    states: dict[str, str] = {}
    offset: int | None = 0
    while offset is not None:
        if len(states) >= bounds.max_modules:
            return None
        outcome = await inspector.modules(name, route, offset, bounds.page)
        if not outcome.ok:
            return None
        for row in outcome.value.page.items:
            if isinstance(row.get("name"), str):
                states[row["name"]] = str(row.get("state") or "unknown")
        offset = outcome.value.page.next_offset
    return states


async def read_fields(inspector: Inspector, name: str, model: str, route: str | None = None,
                      bounds: LiveBounds = LiveBounds()) -> LiveFields:
    """One model's fields; the modules that own them when ir.model.fields is readable."""
    found: dict[str, LiveField] = {}
    offset: int | None = 0
    while offset is not None and len(found) < bounds.max_fields:
        size = min(bounds.page, bounds.max_fields - len(found))
        outcome = await inspector.fields(name, model, route, offset, size)
        if not outcome.ok:
            problem = outcome.problems[0]
            status = {ErrorCode.ACCESS_DENIED: Status.DENIED, ErrorCode.UNSUPPORTED: Status.MISSING}.get(
                problem.code, Status.FAILED)
            return LiveFields(model, status, message=f"{problem.code.value}: {problem.message}")
        route = outcome.value.route
        for row in outcome.value.page.items:
            live = LiveField.from_row(row)
            if live is not None:
                found[live.name] = live
        offset = outcome.value.page.next_offset
    owners = await _field_owners(inspector, name, model, route, bounds)
    if owners is not None:
        found = {n: replace(f, modules=owners.get(n, ())) for n, f in found.items()}
    return LiveFields(model, Status.LOADED, dict(sorted(found.items())), truncated=offset is not None,
                      owners=owners is not None)


async def _field_owners(inspector: Inspector, name: str, model: str, route: str | None,
                        bounds: LiveBounds) -> dict[str, tuple[str, ...]] | None:
    owners: dict[str, tuple[str, ...]] = {}
    offset: int | None = 0
    while offset is not None and len(owners) < bounds.max_fields:
        outcome = await inspector.field_modules(name, model, FIELD_MODULES, route, offset, bounds.page)
        if not outcome.ok:
            return None  # not readable by this user (Settings rights): the fields stay, without owners
        for row in outcome.value.page.items:
            if isinstance(row.get("name"), str):
                text = row.get("modules")
                owners[row["name"]] = tuple(m.strip() for m in text.split(",") if m.strip()) \
                    if isinstance(text, str) else ()
        offset = outcome.value.page.next_offset
    return owners
