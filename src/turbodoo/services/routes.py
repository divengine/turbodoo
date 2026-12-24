# SPDX-License-Identifier: GPL-3.0-or-later
"""Route adapters: the one interface every way of reaching an Odoo instance implements (#11, #6, #12).

An adapter knows one ``RouteKind``: the JSON-2 API (``turbodoo.services.json2``), an ``odoo-bin shell``
on this machine, in a container or over ssh (``turbodoo.services.shells``). It is given a ``Target``,
one route of one instance with the secret its provider gave, and it does read-only work only:

- ``probe``: which server, which database, which user this route acts as;
- ``models``, ``fields``, ``modules``: metadata, one bounded page at a time;
- ``catalogue`` and ``field_modules``: the same metadata with the modules that own each model and field
  (Window > Odoo models, #36).

A failure is a ``RouteError`` with a ``Problem`` (its stable code, the instance and the route, the model
and method when there is one) and the ``Evidence`` of what was observed. The caller records it on that
route only (``RouteSession.observe``); an adapter never tries another route, another provider or another
URL. No adapter writes a record, runs SQL or runs code given by the user.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from turbodoo.core.capabilities import Evidence, EvidenceKind, ServerIdentity
from turbodoo.core.instances import InstanceDef, RouteDef, RouteKind
from turbodoo.core.problems import ErrorCode, Problem

MAX_PAGE = 500  # the most rows one call returns: larger requests are cut to it


def now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Target:
    """One route of one instance, ready to use. ``secret`` is never shown, compared in a report or logged."""

    instance: InstanceDef
    route: RouteDef
    root: Path | None = None      # the workspace folder: the route's relative paths are relative to it
    secret: str | None = field(default=None, repr=False)
    timeout: float = 30.0
    hidden_variables: frozenset[str] = frozenset()  # credential variables a child process must not inherit

    def problem(self, code: ErrorCode, message: str, **where) -> Problem:
        return Problem(code, message, instance=self.instance.name, route=self.route.name, **where)


class RouteError(Exception):
    """What went wrong on one route: a ``Problem`` and the evidence for it (never a secret, never a traceback)."""

    def __init__(self, problem: Problem, evidence: Evidence) -> None:
        super().__init__(problem.message)
        self.problem = problem
        self.evidence = evidence


def fail(target: Target, code: ErrorCode, message: str, ref: str = "", **where) -> RouteError:
    return RouteError(target.problem(code, message, **where), Evidence(EvidenceKind.ERROR, message, ref, now()))


@dataclass(frozen=True)
class Probe:
    """What a probe learned: the identity on the server, and the evidence (version first, then the access)."""

    identity: ServerIdentity
    evidence: tuple[Evidence, ...]


@dataclass(frozen=True)
class Page:
    """One bounded page of rows, and where the next one starts."""

    items: tuple[Mapping[str, object], ...]
    offset: int
    limit: int
    total: int | None = None  # every row there is, when the route can count them

    @property
    def next_offset(self) -> int | None:
        end = self.offset + len(self.items)
        if self.total is not None:
            return end if end < self.total else None
        return end if len(self.items) >= self.limit else None

    def to_dict(self) -> dict[str, object]:
        return {"offset": self.offset, "limit": self.limit, "total": self.total, "next_offset": self.next_offset,
                "items": [dict(item) for item in self.items]}


def bounded(offset: int, limit: int) -> tuple[int, int]:
    return max(0, offset), max(1, min(limit, MAX_PAGE))


class Adapter:
    """The base of every adapter: what it does not implement is ``UNSUPPORTED`` on its route, never attempted."""

    kind: RouteKind
    functional = True  # False: a stand-in (tests), labelled non-functional in the interface

    async def probe(self, target: Target) -> Probe:
        raise fail(target, ErrorCode.UNSUPPORTED, f"{self.kind.value} routes cannot be probed yet")

    async def models(self, target: Target, offset: int, limit: int) -> Page:
        raise fail(target, ErrorCode.UNSUPPORTED, f"listing models is not available on {self.kind.value} routes")

    async def fields(self, target: Target, model: str, offset: int, limit: int) -> Page:
        raise fail(target, ErrorCode.UNSUPPORTED, f"listing fields is not available on {self.kind.value} routes")

    async def modules(self, target: Target, offset: int, limit: int) -> Page:
        raise fail(target, ErrorCode.UNSUPPORTED, f"listing modules is not available on {self.kind.value} routes")

    async def catalogue(self, target: Target, offset: int, limit: int) -> Page:
        raise fail(target, ErrorCode.UNSUPPORTED, f"reading live models is not available on {self.kind.value} routes")

    async def field_modules(self, target: Target, model: str, offset: int, limit: int) -> Page:
        raise fail(target, ErrorCode.UNSUPPORTED, f"reading fields' modules is not available on {self.kind.value} "
                   "routes")

    async def call(self, target: Target, model: str, method: str, params: Mapping[str, object],
                   operation: str) -> object:
        """One public ORM method with named parameters (OQL, docs/architecture/oql.md, 4): the decoded answer."""
        raise fail(target, ErrorCode.UNSUPPORTED, f"OQL is not available on {self.kind.value} routes")
