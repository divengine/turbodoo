# SPDX-License-Identifier: GPL-3.0-or-later
"""A session with one target: what it knows, when that knowledge ends, and the gate before each operation.

The session lives in memory only. Its ``CapabilityReport`` is never written
with a profile; it is built when the session connects and thrown away (a new
*generation*) whenever authorization may have changed
(docs/architecture/targets-and-capabilities.md, 7).

``require()`` fails closed: an operation runs only on capabilities known to be
``SUPPORTED``. A permission that is still ``UNKNOWN`` gives ``ATTEMPT`` for a
read-only operation: the read itself is the probe, and its result is recorded.
Nothing unknown is ever shown as allowed.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from turbodoo.core.capabilities import (
    Capability,
    CapabilityReport,
    Evidence,
    EvidenceKind,
    Finding,
    PermissionKey,
    ServerIdentity,
    State,
    baseline,
)
from turbodoo.core.problems import ErrorCode, Problem
from turbodoo.core.profiles import ConnectionProfile
from turbodoo.core.targets import OdooTarget, TargetKind
from turbodoo.core.versions import SupportLevel, support_level


class Decision(enum.Enum):
    ALLOW = "allow"      # everything needed is known to be supported
    ATTEMPT = "attempt"  # read-only, permission not established: the call is the probe
    REFUSE = "refuse"    # see the problem


@dataclass(frozen=True)
class Gate:
    decision: Decision
    problem: Problem | None = None


@dataclass(frozen=True)
class OperationSpec:
    """What an operation needs. Declared once, next to the service that runs it."""

    name: str
    kinds: frozenset[TargetKind] = frozenset({TargetKind.ODOO_INSTANCE})
    requires: tuple[Capability, ...] = ()
    permission: PermissionKey | None = None
    mutating: bool = False
    any_version: bool = False  # identity-only operations work on any version, to say what it is


# The operations of #6, as data: the contract's examples (the services come with #6).
INSTANCE_INFO = OperationSpec("instance.info", any_version=True)
LIST_MODELS = OperationSpec("instance.models", requires=(Capability.API_JSON2,),
                            permission=PermissionKey("ir.model", "search_read"))
LIST_MODULES = OperationSpec("instance.modules", requires=(Capability.API_JSON2,),
                             permission=PermissionKey("ir.module.module", "search_read"))
SCAN_ADDONS = OperationSpec("addons.scan", kinds=frozenset({TargetKind.LOCAL_SOURCE}),
                            requires=(Capability.SOURCE_READ,))


def list_fields(model: str) -> OperationSpec:
    return OperationSpec("instance.fields", requires=(Capability.API_JSON2,),
                         permission=PermissionKey(model, "fields_get"))


_REFUSAL = {State.UNSUPPORTED: ErrorCode.UNSUPPORTED, State.DENIED: ErrorCode.ACCESS_DENIED,
            State.UNKNOWN: ErrorCode.CAPABILITY_UNKNOWN}

_LEVEL_TEXT = {
    SupportLevel.PLANNED: "Odoo {v} is planned (through the legacy RPC) but not supported yet",
    SupportLevel.OUT_OF_SCOPE: "Odoo {v} is outside Turbodoo's scope (19 and 20 are supported first)",
    SupportLevel.UNKNOWN: "Odoo {v} is newer than this Turbodoo knows; it is not assumed to work",
}


class TargetSession:
    """One target, in memory. Mutating methods replace the report; findings themselves never change."""

    def __init__(self, target: OdooTarget, profile: ConnectionProfile | None = None) -> None:
        if (target.kind is TargetKind.ODOO_INSTANCE) != (profile is not None):
            raise ValueError("an instance is reached through a profile, and a local folder without one")
        self.target = target
        self.profile = profile
        self.report: CapabilityReport = baseline(target)
        self.last_invalidation: str | None = None

    @property
    def generation(self) -> int:
        return self.report.generation

    # -------------------------------------------------------------- what is learned
    def identify(self, identity: ServerIdentity, evidence: Evidence) -> None:
        """The server said who it is. A different identity than before ends what the session knew."""
        known = self.report.identity
        if known is not None and known != identity:
            self.invalidate("the server's identity changed")
        fresh = baseline(self.target, identity.version, generation=self.generation)
        caps = dict(fresh.capabilities)
        caps.update({c: f for c, f in self.report.capabilities.items()
                     if any(e.kind in (EvidenceKind.PROBED, EvidenceKind.ERROR) for e in f.evidence)})
        caps[Capability.SERVER_VERSION] = Finding(State.SUPPORTED, (evidence,))
        self.report = CapabilityReport(self.target, self.generation, identity, caps, dict(self.report.permissions))

    def record_capability(self, capability: Capability, finding: Finding) -> None:
        self.report = self.report.with_capability(capability, finding)

    def record_permission(self, key: PermissionKey, finding: Finding) -> None:
        self.report = self.report.with_permission(key, finding)

    def observe(self, problem: Problem, evidence: Evidence) -> None:
        """Apply what a failure says (section 7.2 of the design): never wider than what it shows."""
        if problem.code is ErrorCode.AUTHENTICATION:
            self.invalidate("the key was refused")
            self.record_capability(Capability.API_JSON2, Finding(State.UNKNOWN, (evidence,)))
        elif problem.code is ErrorCode.ACCESS_DENIED and problem.model and problem.method:
            self.record_permission(PermissionKey(problem.model, problem.method), Finding(State.DENIED, (evidence,)))
        elif problem.capability is not None and problem.code in (ErrorCode.UNSUPPORTED, ErrorCode.ACCESS_DENIED,
                                                                 ErrorCode.API_UNAVAILABLE):
            state = {ErrorCode.UNSUPPORTED: State.UNSUPPORTED, ErrorCode.ACCESS_DENIED: State.DENIED,
                     ErrorCode.API_UNAVAILABLE: State.UNKNOWN}[problem.code]
            self.record_capability(Capability(problem.capability), Finding(state, (evidence,)))
        # NETWORK and UNEXPECTED_RESPONSE change nothing: they say nothing about rights or capabilities

    def invalidate(self, reason: str) -> None:
        """Forget everything learned, the identity included: a new generation starts from the baseline."""
        self.report = baseline(self.target, generation=self.generation + 1)
        self.last_invalidation = reason

    def refresh(self) -> None:
        """The user asked to look again (for example after their groups were changed)."""
        self.invalidate("refresh requested")

    # -------------------------------------------------------------- the gate
    def require(self, spec: OperationSpec) -> Gate:
        def refuse(code: ErrorCode, message: str, **where) -> Gate:
            return Gate(Decision.REFUSE, Problem(code, message, profile=self.target.profile, operation=spec.name,
                                                 **where))

        if spec.mutating:
            return refuse(ErrorCode.READ_ONLY, "Turbodoo makes no changes yet: every operation is read-only")
        if self.target.kind not in spec.kinds:
            return refuse(ErrorCode.UNSUPPORTED, f"{spec.name} does not apply to a {self.target.kind.value}")
        if self.target.kind is TargetKind.ODOO_INSTANCE and not spec.any_version:
            identity = self.report.identity
            if identity is None:
                return refuse(ErrorCode.CAPABILITY_UNKNOWN, "the instance's version is not known yet: connect first")
            level = support_level(identity.version)
            if level is not SupportLevel.INITIAL_TARGET:
                return refuse(ErrorCode.UNSUPPORTED, _LEVEL_TEXT[level].format(v=identity.version.series))
        for capability in spec.requires:
            finding = self.report.capability(capability)
            if finding.state is not State.SUPPORTED:
                return Gate(Decision.REFUSE, Problem(
                    _REFUSAL[finding.state], f"{capability.value} is {finding.state.value}",
                    profile=self.target.profile, operation=spec.name, capability=capability.value,
                    evidence=finding.evidence))
        if spec.permission is not None:
            finding = self.report.permission(spec.permission)
            if finding.state is State.UNKNOWN:
                return Gate(Decision.ATTEMPT)
            if finding.state is not State.SUPPORTED:
                return Gate(Decision.REFUSE, Problem(
                    _REFUSAL[finding.state], f"{spec.permission.method} on {spec.permission.model} is "
                    f"{finding.state.value} for this user", profile=self.target.profile, operation=spec.name,
                    model=spec.permission.model, method=spec.permission.method,
                    evidence=finding.evidence))
        return Gate(Decision.ALLOW)
