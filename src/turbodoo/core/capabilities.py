# SPDX-License-Identifier: GPL-3.0-or-later
"""Capabilities and permissions, each in one of four states and always with evidence.

Every finding has a **scope** (docs/architecture/targets-and-capabilities.md, 7):

- a source root of the workspace, or one **route** of one instance: findings
  learned through the JSON-2 route say nothing about the shell route of the
  same instance, and the reverse;
- within a route, a **capability** (what the route offers: its kind, the
  server's version, the hosting plan) or a **permission** (whether the
  identity of *this route* may run *this method* on *this model*).

A ``SUPPORTED`` capability never implies a permission, and a ``DENIED``
permission on one model says nothing about another model or another route.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from turbodoo.core.instances import SHELL_ROUTES, InstanceDef, RouteDef, RouteKind
from turbodoo.core.versions import OdooVersion
from turbodoo.core.workspace import SourceRoot


class State(enum.Enum):
    SUPPORTED = "supported"      # offered, and the evidence says how we know
    UNSUPPORTED = "unsupported"  # this resource or route cannot do it: its kind, version or Turbodoo's policy
    UNKNOWN = "unknown"          # not established (not probed, or the probe was inconclusive)
    DENIED = "denied"            # offered, but this route's identity may not use it


class EvidenceKind(enum.Enum):
    DOCUMENTED = "documented"  # Odoo's official documentation says so; not yet observed here
    PROBED = "probed"          # observed through this route in this session
    CONFIGURED = "configured"  # follows from the settings the user gave
    POLICY = "policy"          # Turbodoo's own rule (read-only)
    ERROR = "error"            # an error answer through this route


@dataclass(frozen=True)
class Evidence:
    kind: EvidenceKind
    detail: str                          # for people; never a secret, never a traceback
    ref: str = ""                        # "D1", "GET /web/version 200", "odoo.exceptions.AccessError"...
    observed_at: datetime | None = None  # given by the caller: the core never reads the clock

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"kind": self.kind.value, "detail": self.detail}
        if self.ref:
            data["ref"] = self.ref
        if self.observed_at is not None:
            data["observed_at"] = self.observed_at.isoformat()
        return data


class Capability(enum.Enum):
    """Only capabilities with a use case; a new one comes with its use case."""

    SOURCE_READ = "source.read"          # a source root's files can be read (#5)
    SERVER_VERSION = "server.version"    # the route says which Odoo it reaches (#6, #12)
    API_JSON2 = "api.json2"              # /json/2/ accepts this route's credential (#6)
    API_LEGACY_RPC = "api.legacy_rpc"    # /xmlrpc/2 or /jsonrpc accepts it (18, later)
    ODOO_SHELL = "odoo.shell"            # an Odoo shell opens on the instance's database (#12)
    RECORDS_WRITE = "records.write"      # any change to data: a JSON-2 route with "writes": true (oql.md, 6)


# The capability that says a route works at all.
PRIMARY = {RouteKind.JSON2: Capability.API_JSON2, RouteKind.LEGACY_RPC: Capability.API_LEGACY_RPC,
           **{kind: Capability.ODOO_SHELL for kind in SHELL_ROUTES}}


@dataclass(frozen=True)
class Finding:
    state: State
    evidence: tuple[Evidence, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {"state": self.state.value, "evidence": [e.to_dict() for e in self.evidence]}


NOT_ESTABLISHED = Finding(State.UNKNOWN, (Evidence(EvidenceKind.POLICY, "not established in this session"),))


@dataclass(frozen=True)
class PermissionKey:
    model: str   # "ir.model", "ir.module.module", "res.partner"
    method: str  # the Odoo method: "search_read", "fields_get"...


@dataclass(frozen=True)
class Scope:
    """What a report is about: one source root, or one route of one instance. Never a credential."""

    resource: str                   # "source" or "route"
    name: str                       # the source's name, or the route's name
    locator: str                    # the source's path, or the route's endpoint
    instance: str | None = None
    route_kind: RouteKind | None = None
    database: str | None = None     # the instance's database, as configured

    @classmethod
    def of_source(cls, source: SourceRoot) -> Scope:
        return cls("source", source.name, source.path)

    @classmethod
    def of_route(cls, instance: InstanceDef, route: RouteDef) -> Scope:
        return cls("route", route.name, route.endpoint, instance.name, route.kind, instance.database)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"resource": self.resource, "name": self.name, "locator": self.locator}
        if self.instance is not None:
            data.update(instance=self.instance, kind=self.route_kind.value)
        if self.database is not None:
            data["database"] = self.database
        return data


@dataclass(frozen=True)
class ServerIdentity:
    """What one route reports about the server and about who it is there. A change ends what it knew."""

    version: OdooVersion
    database: str | None = None  # the database the route actually opened, when it can tell
    user_id: int | None = None   # the user this route acts as: an API key's user, or the shell's superuser

    def to_dict(self) -> dict[str, object]:
        return {"version": self.version.reported or self.version.series, "series": self.version.series,
                "database": self.database, "user_id": self.user_id}


@dataclass(frozen=True)
class CapabilityReport:
    """What one session knows about one scope. Session-scoped: never stored with settings."""

    scope: Scope
    generation: int = 0
    identity: ServerIdentity | None = None
    capabilities: Mapping[Capability, Finding] = field(default_factory=dict)
    permissions: Mapping[PermissionKey, Finding] = field(default_factory=dict)

    def capability(self, capability: Capability) -> Finding:
        return self.capabilities.get(capability, NOT_ESTABLISHED)

    def permission(self, key: PermissionKey) -> Finding:
        return self.permissions.get(key, NOT_ESTABLISHED)

    def with_capability(self, capability: Capability, finding: Finding) -> CapabilityReport:
        return replace(self, capabilities={**self.capabilities, capability: finding})

    def with_permission(self, key: PermissionKey, finding: Finding) -> CapabilityReport:
        return replace(self, permissions={**self.permissions, key: finding})

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"scope": self.scope.to_dict(), "generation": self.generation}
        if self.identity is not None:
            data["server"] = self.identity.to_dict()
        data["capabilities"] = {c.value: self.capability(c).to_dict() for c in Capability if c in self.capabilities}
        data["permissions"] = [{"model": k.model, "method": k.method, **f.to_dict()}
                               for k, f in sorted(self.permissions.items(), key=lambda kv: (kv[0].model, kv[0].method))]
        return data


READ_ONLY = Finding(State.UNSUPPORTED, (Evidence(
    EvidenceKind.POLICY, "changes are off for this route: only a JSON-2 route whose settings say \"writes\": true "
    "may change records, each change confirmed"),))
WRITES_ALLOWED = Finding(State.SUPPORTED, (Evidence(
    EvidenceKind.CONFIGURED, "the route's settings say \"writes\": true: each change is confirmed after a "
    "preview (docs/architecture/oql.md, 6)"),))


def source_baseline(source: SourceRoot, *, generation: int = 0) -> CapabilityReport:
    """A source root before it is read: ``source.read`` is learned by reading it (#5)."""
    return CapabilityReport(Scope.of_source(source), generation, capabilities={Capability.SOURCE_READ: NOT_ESTABLISHED})


def route_baseline(instance: InstanceDef, route: RouteDef, version: OdooVersion | None = None, *,
                   generation: int = 0) -> CapabilityReport:
    """What is known about a route before it is probed: its kind, Turbodoo's policy and the documentation.

    The version only changes what the documentation says. It never refuses a route by itself.
    """
    primary = PRIMARY[route.kind]
    caps: dict[Capability, Finding] = {Capability.SERVER_VERSION: NOT_ESTABLISHED, primary: NOT_ESTABLISHED,
                                       Capability.RECORDS_WRITE: WRITES_ALLOWED
                                       if route.kind is RouteKind.JSON2 and route.writes else READ_ONLY}
    if route.kind is RouteKind.JSON2 and version is not None:
        if version.major < 19:
            caps[primary] = Finding(State.UNSUPPORTED, (
                Evidence(EvidenceKind.DOCUMENTED, "the JSON-2 API exists from Odoo 19", ref="D1"),))
        else:
            caps[primary] = Finding(State.UNKNOWN, (
                Evidence(EvidenceKind.DOCUMENTED, "Odoo documents the JSON-2 API from 19; not yet confirmed "
                         "here (it may also depend on the hosting plan)", ref="D1"),))
    elif route.kind is RouteKind.LEGACY_RPC and version is not None and version.major >= 22:
        caps[primary] = Finding(State.UNKNOWN, (
            Evidence(EvidenceKind.DOCUMENTED, "the legacy RPC is scheduled for removal in Odoo 22", ref="D5"),))
    return CapabilityReport(Scope.of_route(instance, route), generation, capabilities=caps)
