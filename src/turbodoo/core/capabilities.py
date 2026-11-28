# SPDX-License-Identifier: GPL-3.0-or-later
"""Capabilities and permissions, each in one of four states and always with evidence.

Two questions are kept apart (docs/architecture/targets-and-capabilities.md, section 6):

- a **capability**: what the target offers (its kind, version, protocol, plan);
- a **permission**: whether *this user* may do *this operation* on *this model*.

A ``SUPPORTED`` capability never implies a permission, and a ``DENIED``
permission on one model says nothing about another model.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from turbodoo.core.targets import OdooTarget, TargetKind
from turbodoo.core.versions import OdooVersion


class State(enum.Enum):
    SUPPORTED = "supported"      # offered, and the evidence says how we know
    UNSUPPORTED = "unsupported"  # this target cannot do it: its kind, version, protocol or Turbodoo's policy
    UNKNOWN = "unknown"          # not established (not probed, or the probe was inconclusive)
    DENIED = "denied"            # offered, but this identity may not use it


class EvidenceKind(enum.Enum):
    DOCUMENTED = "documented"  # Odoo's official documentation says so (reuse-study.md, 5.2); not yet observed here
    PROBED = "probed"          # observed on this target in this session
    CONFIGURED = "configured"  # follows from the profile or the target the user gave
    POLICY = "policy"          # Turbodoo's own rule (read-only, version scope)
    ERROR = "error"            # an error answer from the target


@dataclass(frozen=True)
class Evidence:
    kind: EvidenceKind
    detail: str                         # for people; never a secret, never a traceback
    ref: str = ""                       # "D1", "GET /web/version 200", "odoo.exceptions.AccessError"...
    observed_at: datetime | None = None  # given by the caller: the core never reads the clock

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"kind": self.kind.value, "detail": self.detail}
        if self.ref:
            data["ref"] = self.ref
        if self.observed_at is not None:
            data["observed_at"] = self.observed_at.isoformat()
        return data


class Capability(enum.Enum):
    """Only capabilities with a use case in #5 or #6; a new one comes with its use case."""

    SOURCE_READ = "source.read"          # addon files can be read (#5)
    SERVER_VERSION = "server.version"    # GET /web/version answers (#6)
    API_JSON2 = "api.json2"              # /json/2/ accepts this key (#6)
    API_LEGACY_RPC = "api.legacy_rpc"    # /xmlrpc/2 or /jsonrpc (18, later)
    RECORDS_WRITE = "records.write"      # any change to data: unsupported by policy for now


@dataclass(frozen=True)
class Finding:
    state: State
    evidence: tuple[Evidence, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {"state": self.state.value, "evidence": [e.to_dict() for e in self.evidence]}


NOT_ESTABLISHED = Finding(State.UNKNOWN, (Evidence(EvidenceKind.POLICY, "not established in this session"),))


@dataclass(frozen=True)
class PermissionKey:
    model: str      # "ir.model", "ir.module.module", "res.partner"
    method: str  # the Odoo method: "search_read", "fields_get"...


@dataclass(frozen=True)
class ServerIdentity:
    """What the target says about itself; a change of any of it ends what the session knew."""

    version: OdooVersion
    user_id: int | None = None  # res.users/context_get, once authenticated


@dataclass(frozen=True)
class CapabilityReport:
    """What one session knows about one target. Session-scoped: never stored with a profile."""

    target: OdooTarget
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
        data: dict[str, object] = {"target": self.target.to_dict(), "generation": self.generation}
        if self.identity is not None:
            data["server"] = {"version": self.identity.version.reported or self.identity.version.series,
                              "series": self.identity.version.series, "user_id": self.identity.user_id}
        data["capabilities"] = {c.value: self.capability(c).to_dict() for c in Capability}
        data["permissions"] = [{"model": k.model, "method": k.method, **f.to_dict()}
                               for k, f in sorted(self.permissions.items(), key=lambda kv: (kv[0].model, kv[0].method))]
        return data


def baseline(target: OdooTarget, version: OdooVersion | None = None, *, generation: int = 0) -> CapabilityReport:
    """What is known before anything is probed: the target's kind, Turbodoo's policy, and the documentation."""
    read_only = Finding(State.UNSUPPORTED, (Evidence(EvidenceKind.POLICY, "Turbodoo is read-only for now"),))
    caps: dict[Capability, Finding] = {Capability.RECORDS_WRITE: read_only}
    if target.kind is TargetKind.LOCAL_SOURCE:
        no_server = Finding(State.UNSUPPORTED, (Evidence(EvidenceKind.CONFIGURED, "a local folder has no server"),))
        caps.update({Capability.SERVER_VERSION: no_server, Capability.API_JSON2: no_server,
                     Capability.API_LEGACY_RPC: no_server})
        # SOURCE_READ stays UNKNOWN until the folder is actually read (#5)
    else:
        caps[Capability.SOURCE_READ] = Finding(State.UNSUPPORTED, (
            Evidence(EvidenceKind.CONFIGURED, "an instance reached through its API gives no access to its files"),))
        if version is not None and version.major < 19:
            caps[Capability.API_JSON2] = Finding(State.UNSUPPORTED, (
                Evidence(EvidenceKind.DOCUMENTED, "the JSON-2 API exists from Odoo 19", ref="D1"),))
        elif version is not None:
            caps[Capability.API_JSON2] = Finding(State.UNKNOWN, (
                Evidence(EvidenceKind.DOCUMENTED, "Odoo documents the JSON-2 API for this version; not yet confirmed "
                         "here (it may also depend on the hosting plan)", ref="D1"),))
    return CapabilityReport(target=target, generation=generation, capabilities=caps)
