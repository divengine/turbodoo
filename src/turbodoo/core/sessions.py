# SPDX-License-Identifier: GPL-3.0-or-later
"""Sessions: what is known about one source root or one instance, when that knowledge ends, and the gate.

Sessions live in memory only. Nothing here is global: there is no active
instance, no active key and no shared report. Commander opens two
``InstanceSession`` objects, and nothing one learns reaches the other
(docs/architecture/targets-and-capabilities.md, 8).

An ``InstanceSession`` holds one ``RouteSession`` per configured route. Each
route has its own report, generation and identity: an authentication failure
on the API route ends what the API route knew, and nothing else.

``require()`` fails closed. An operation runs on one route, chosen by the
user or by the instance's route order, and never moves to another route
after a refusal: another route may act as another user (a shell runs as the
superuser), so a fallback would change privileges silently.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from turbodoo.core.capabilities import (
    PRIMARY,
    Capability,
    CapabilityReport,
    Evidence,
    EvidenceKind,
    Finding,
    PermissionKey,
    ServerIdentity,
    State,
    route_baseline,
    source_baseline,
)
from turbodoo.core.instances import EXECUTING_ROUTES, HTTP_ROUTES, SHELL_ROUTES, InstanceDef, RouteDef, RouteKind
from turbodoo.core.problems import ErrorCode, Problem
from turbodoo.core.versions import SupportLevel, support_level
from turbodoo.core.workspace import SourceRoot

# (route kind, exact series) verified on real installations. None yet: nothing is claimed as tested.
VERIFIED: frozenset[tuple[RouteKind, str]] = frozenset()


class Decision(enum.Enum):
    ALLOW = "allow"      # everything needed is known to be supported
    ATTEMPT = "attempt"  # read-only, permission not established: the call is the probe
    REFUSE = "refuse"    # see the problem
    CONFIRM = "confirm"  # a change: runs only with the confirmation the user gave to its preview (oql.md, 6.2)


class Resource(enum.Enum):
    SOURCE = "source"      # a source root of the workspace
    INSTANCE = "instance"  # a logical Odoo instance, through one of its routes


@dataclass(frozen=True)
class Gate:
    decision: Decision
    problem: Problem | None = None
    route: str | None = None                 # the route the operation runs on
    support: SupportLevel | None = None      # where the server's version stands in Turbodoo's plan
    verified: bool = False                   # (route kind, series) in VERIFIED: tested, not only expected


@dataclass(frozen=True)
class OperationSpec:
    """What an operation needs. Declared once, by the feature that owns it, next to its service."""

    name: str
    on: Resource = Resource.INSTANCE
    routes: tuple[RouteKind, ...] = ()       # the route kinds that can run it (instances)
    requires: tuple[Capability, ...] = ()    # beyond the route's primary capability
    permission: PermissionKey | None = None
    mutating: bool = False
    probe: bool = False                      # it establishes identity and capabilities: runs before they are known


ALL_ROUTES = tuple(k for k in RouteKind if k in HTTP_ROUTES | SHELL_ROUTES)

# Examples of the contract, one per feature area; each service declares its own (#5, #6, #12).
SCAN_ADDONS = OperationSpec("development.addons.scan", on=Resource.SOURCE, requires=(Capability.SOURCE_READ,))
INSTANCE_INFO = OperationSpec("instances.info", routes=ALL_ROUTES, probe=True)
LIST_MODELS = OperationSpec("instances.models", routes=(RouteKind.JSON2,),
                            permission=PermissionKey("ir.model", "search_read"))
LIST_MODULES = OperationSpec("instances.modules", routes=(RouteKind.JSON2, *sorted(SHELL_ROUTES, key=lambda k: k.value)),
                             permission=PermissionKey("ir.module.module", "search_read"))


def list_fields(model: str) -> OperationSpec:
    return OperationSpec("instances.fields", routes=(RouteKind.JSON2,), permission=PermissionKey(model, "fields_get"))


_REFUSAL = {State.UNSUPPORTED: ErrorCode.UNSUPPORTED, State.DENIED: ErrorCode.ACCESS_DENIED,
            State.UNKNOWN: ErrorCode.CAPABILITY_UNKNOWN}


def _record_failure(report: CapabilityReport, problem: Problem, evidence: Evidence) -> CapabilityReport:
    """What a failure may change (section 8.3): never wider than what it shows. AUTHENTICATION is the caller's."""
    if problem.code is ErrorCode.ACCESS_DENIED and problem.model and problem.method:
        return report.with_permission(PermissionKey(problem.model, problem.method), Finding(State.DENIED, (evidence,)))
    if problem.capability is not None and problem.code in (ErrorCode.UNSUPPORTED, ErrorCode.ACCESS_DENIED,
                                                           ErrorCode.API_UNAVAILABLE):
        state = {ErrorCode.UNSUPPORTED: State.UNSUPPORTED, ErrorCode.ACCESS_DENIED: State.DENIED,
                 ErrorCode.API_UNAVAILABLE: State.UNKNOWN}[problem.code]
        return report.with_capability(Capability(problem.capability), Finding(state, (evidence,)))
    return report  # NETWORK and UNEXPECTED_RESPONSE say nothing about rights or capabilities


class SourceSession:
    """One source root of the workspace, in memory."""

    def __init__(self, source: SourceRoot) -> None:
        self.source = source
        self.report = source_baseline(source)

    def record_capability(self, capability: Capability, finding: Finding) -> None:
        self.report = self.report.with_capability(capability, finding)

    def require(self, spec: OperationSpec) -> Gate:
        def refuse(code: ErrorCode, message: str, **where) -> Gate:
            return Gate(Decision.REFUSE, Problem(code, message, source=self.source.name, operation=spec.name, **where))

        if spec.mutating:
            return refuse(ErrorCode.READ_ONLY, "a source root is never changed by an operation")
        if spec.on is not Resource.SOURCE:
            return refuse(ErrorCode.UNSUPPORTED, f"{spec.name} works on an Odoo instance, not on a source root")
        for capability in spec.requires:
            finding = self.report.capability(capability)
            if finding.state is not State.SUPPORTED:
                return refuse(_REFUSAL[finding.state], f"{capability.value} is {finding.state.value}",
                              capability=capability.value, evidence=finding.evidence)
        return Gate(Decision.ALLOW)


class RouteSession:
    """One route of one instance: its own report, generation and identity."""

    def __init__(self, instance: InstanceDef, route: RouteDef) -> None:
        self.instance = instance
        self.route = route
        self.report = route_baseline(instance, route)
        self.last_invalidation: str | None = None

    @property
    def generation(self) -> int:
        return self.report.generation

    @property
    def identity(self) -> ServerIdentity | None:
        return self.report.identity

    def identify(self, identity: ServerIdentity, evidence: Evidence) -> None:
        """The route said which server and which user it reaches. Another identity than before ends what it knew."""
        known = self.report.identity
        if known is not None and known != identity:
            self.invalidate("the server's identity changed")
        fresh = route_baseline(self.instance, self.route, identity.version, generation=self.generation)
        caps = dict(fresh.capabilities)
        caps.update({c: f for c, f in self.report.capabilities.items()
                     if any(e.kind in (EvidenceKind.PROBED, EvidenceKind.ERROR) for e in f.evidence)})
        caps[Capability.SERVER_VERSION] = Finding(State.SUPPORTED, (evidence,))
        self.report = CapabilityReport(self.report.scope, self.generation, identity, caps, dict(self.report.permissions))

    def record_capability(self, capability: Capability, finding: Finding) -> None:
        self.report = self.report.with_capability(capability, finding)

    def record_permission(self, key: PermissionKey, finding: Finding) -> None:
        self.report = self.report.with_permission(key, finding)

    def observe(self, problem: Problem, evidence: Evidence) -> None:
        """Apply what a failure through this route says, to this route only."""
        if problem.code is ErrorCode.AUTHENTICATION:
            self.invalidate("the credential was refused")
            self.record_capability(PRIMARY[self.route.kind], Finding(State.UNKNOWN, (evidence,)))
        else:
            self.report = _record_failure(self.report, problem, evidence)

    def invalidate(self, reason: str) -> None:
        """Forget everything this route learned, the identity included: a new generation from the baseline."""
        self.report = route_baseline(self.instance, self.route, generation=self.generation + 1)
        self.last_invalidation = reason

    def gate(self, spec: OperationSpec) -> Gate:
        """The checks that belong to the route: identity, capabilities, permission."""
        identity = self.report.identity
        level = support_level(identity.version) if identity else None
        verified = identity is not None and (self.route.kind, identity.version.series) in VERIFIED

        def refuse(code: ErrorCode, message: str, **where) -> Gate:
            return Gate(Decision.REFUSE, Problem(code, message, instance=self.instance.name, route=self.route.name,
                                                 operation=spec.name, **where), self.route.name, level, verified)

        if spec.probe:
            return Gate(Decision.ALLOW, route=self.route.name, support=level, verified=verified)
        if identity is None:
            return refuse(ErrorCode.CAPABILITY_UNKNOWN, f"route {self.route.name} has not identified the server "
                          "yet: connect first")
        for capability in (PRIMARY[self.route.kind], *spec.requires):
            finding = self.report.capability(capability)
            if finding.state is not State.SUPPORTED:
                return refuse(_REFUSAL[finding.state], f"{capability.value} is {finding.state.value} on route "
                              f"{self.route.name}", capability=capability.value, evidence=finding.evidence)
        if spec.permission is not None:
            finding = self.report.permission(spec.permission)
            if spec.mutating and finding.state in (State.UNKNOWN, State.SUPPORTED):
                return Gate(Decision.CONFIRM, route=self.route.name, support=level, verified=verified)
            if finding.state is State.UNKNOWN:
                return Gate(Decision.ATTEMPT, route=self.route.name, support=level, verified=verified)
            if finding.state is not State.SUPPORTED:
                return refuse(_REFUSAL[finding.state], f"{spec.permission.method} on {spec.permission.model} is "
                              f"{finding.state.value} for the user of route {self.route.name}",
                              model=spec.permission.model, method=spec.permission.method, evidence=finding.evidence)
        if spec.mutating:  # never ALLOW or ATTEMPT: a change always waits for its confirmation
            return Gate(Decision.CONFIRM, route=self.route.name, support=level, verified=verified)
        return Gate(Decision.ALLOW, route=self.route.name, support=level, verified=verified)


class InstanceSession:
    """One logical instance in memory: one ``RouteSession`` per configured route, and nothing shared."""

    def __init__(self, instance: InstanceDef, *, trusted: bool) -> None:
        self.instance = instance
        self.trusted = trusted  # Workspace.trusted: may routes that run programs be used?
        self.routes = {r.name: RouteSession(instance, r) for r in instance.routes}

    def route(self, name: str) -> RouteSession:
        return self.routes[name]

    def mismatch(self) -> Problem | None:
        """Two routes that disagree on the version or the database do not reach the same instance."""
        known = [(name, s.identity) for name, s in self.routes.items() if s.identity is not None]
        for attribute in ("series", "database"):
            values = {}
            for name, identity in known:
                value = identity.version.series if attribute == "series" else identity.database
                if value is not None:
                    values[name] = value
            if len(set(values.values())) > 1:
                detail = ", ".join(f"{n}: {v}" for n, v in values.items())
                return Problem(ErrorCode.IDENTITY_MISMATCH, f"the routes of {self.instance.name} report different "
                               f"{'versions' if attribute == 'series' else 'databases'} ({detail}): check the settings "
                               "before using it", instance=self.instance.name)
        configured = self.instance.database
        for name, identity in known:
            if configured and identity.database and identity.database != configured:
                return Problem(ErrorCode.IDENTITY_MISMATCH, f"route {name} opened database {identity.database}, "
                               f"not {configured}", instance=self.instance.name, route=name)
        return None

    def refresh(self) -> None:
        """The user asked to look again: every route starts a new generation."""
        for session in self.routes.values():
            session.invalidate("refresh requested")

    def require(self, spec: OperationSpec, route: str | None = None) -> Gate:
        def refuse(code: ErrorCode, message: str, **where) -> Gate:
            return Gate(Decision.REFUSE, Problem(code, message, instance=self.instance.name, operation=spec.name,
                                                 **where), where.get("route"))

        if spec.on is not Resource.INSTANCE:
            return refuse(ErrorCode.UNSUPPORTED, f"{spec.name} works on a source root, not on an Odoo instance")
        if route is not None:
            if route not in self.routes:
                return refuse(ErrorCode.NO_ROUTE, f"{self.instance.name} has no route named {route}", route=route)
            chosen = self.routes[route]
            if chosen.route.kind not in spec.routes:
                return refuse(ErrorCode.UNSUPPORTED, f"{spec.name} cannot run on a {chosen.route.kind.value} route",
                              route=route)
        else:
            candidates = [s for s in self.routes.values() if s.route.kind in spec.routes]
            if not candidates:
                kinds = ", ".join(k.value for k in spec.routes)
                return refuse(ErrorCode.NO_ROUTE, f"no route of {self.instance.name} can run {spec.name} "
                              f"(it needs one of: {kinds})")
            chosen = candidates[0]  # the user's order; a refusal never moves to the next one
        if chosen.route.kind in EXECUTING_ROUTES and not self.trusted:
            return refuse(ErrorCode.NOT_TRUSTED, f"route {chosen.route.name} runs a program named by the workspace "
                          "settings: trust this workspace first", route=chosen.route.name)
        if spec.mutating:  # docs/architecture/oql.md, 6.1 and 6.2
            finding = chosen.report.capability(Capability.RECORDS_WRITE)
            if chosen.route.kind is not RouteKind.JSON2 or finding.state is not State.SUPPORTED:
                return refuse(ErrorCode.READ_ONLY, f"route {chosen.route.name} makes no changes: only a JSON-2 route "
                              "whose settings say \"writes\": true may change records", route=chosen.route.name,
                              capability=Capability.RECORDS_WRITE.value, evidence=finding.evidence)
            if not self.trusted:
                return refuse(ErrorCode.NOT_TRUSTED, f"route {chosen.route.name} allows changes in the workspace "
                              "settings: trust this workspace first", route=chosen.route.name)
        if not spec.probe:
            problem = self.mismatch()
            if problem is not None:
                return Gate(Decision.REFUSE, Problem(problem.code, problem.message, instance=problem.instance,
                                                     route=problem.route, operation=spec.name), chosen.route.name)
        return chosen.gate(spec)
