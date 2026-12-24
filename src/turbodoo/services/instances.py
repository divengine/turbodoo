# SPDX-License-Identifier: GPL-3.0-or-later
"""The Instances feature: inspect a configured Odoo instance through one of its routes, read-only (#6, #11, #12).

``Inspector`` is what the CLI (``turbodoo instance ...``) and the interface (Instances > Manage connections,
the Instances window) call. It holds, for one run:

- the settings that were read (``turbodoo.services.settings.Opened``);
- one ``InstanceSession`` per instance it opened, in memory only: two instances opened side by side
  (Commander, later) share no report, no session secret and no generation;
- the run's ``Secrets`` and the route adapters (``turbodoo.services.routes.Adapter``) by kind.

Every operation passes ``InstanceSession.require`` first (docs/architecture/targets-and-capabilities.md,
9.2) and runs on the one route it chose. A route that has not identified the server yet is probed first
(``instance info`` is the probe), with its own credential. A failure is recorded on that route only and
returned; it never moves the operation to another route. What an adapter says is redacted of every
secret in use before anyone sees it.

An instance defined in the user's **global** settings is the user's own: its routes that run programs are
allowed without trusting a workspace. One defined in a workspace needs that workspace trusted (3.5).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Generic, TypeVar

from turbodoo.core.capabilities import (PRIMARY, CapabilityReport, Evidence, EvidenceKind, Finding,
                                        ServerIdentity, State)
from turbodoo.core.instances import (SHELL_ROUTES, CredentialProvider, InstanceDef, RouteDef, RouteKind,
                                     credential_plan)
from turbodoo.core.problems import ErrorCode, Outcome, Problem
from turbodoo.core.sessions import (
    INSTANCE_INFO,
    LIST_MODELS,
    LIST_MODULES,
    VERIFIED,
    Decision,
    Gate,
    InstanceSession,
    OperationSpec,
    list_fields,
)
from turbodoo.core.versions import support_level
from turbodoo.core.workspace import SettingsScope
from turbodoo.i18n import _
from turbodoo.services.credentials import Ask, Secrets
from turbodoo.services.routes import Adapter, Page, RouteError, Target, bounded, now
from turbodoo.services.settings import Opened

DEFAULT_TIMEOUT = 30.0


def default_adapters() -> dict[RouteKind, Adapter]:
    """The adapters of this version, by route kind. A kind without one cannot be probed or used."""
    from turbodoo.services.json2 import Json2Adapter  # noqa: PLC0415 - loaded with the first inspector
    from turbodoo.services.shells import DockerAdapter, OdooShellAdapter, SshAdapter  # noqa: PLC0415

    return {RouteKind.JSON2: Json2Adapter(), RouteKind.ODOO_SHELL: OdooShellAdapter(),
            RouteKind.DOCKER_EXEC: DockerAdapter(), RouteKind.SSH: SshAdapter()}


@dataclass(frozen=True)
class RouteReport:
    """One route after a probe: its report, and what stopped it, if anything."""

    instance: str
    route: RouteDef
    report: CapabilityReport
    problem: Problem | None = None
    adapter: str = "none"  # "available", "stand-in" (not functional) or "none"

    @property
    def identified(self) -> bool:
        return self.report.identity is not None

    def to_dict(self) -> dict[str, object]:
        data = self.report.to_dict()
        identity = self.report.identity
        level = support_level(identity.version).value if identity else None
        data.update(support=level, verified=bool(identity and (self.route.kind, identity.version.series) in VERIFIED),
                    adapter=self.adapter)
        if self.problem is not None:
            data["problem"] = self.problem.to_dict()
        return data


@dataclass(frozen=True)
class Info:
    """``instance info``: every probed route of one instance, and whether they agree on what it is."""

    instance: InstanceDef
    defined_in: SettingsScope | None
    routes: tuple[RouteReport, ...]
    mismatch: Problem | None = None

    @property
    def identified(self) -> bool:
        return any(r.identified for r in self.routes)

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "instance": {"name": self.instance.name, "database": self.instance.database,
                         "defined_in": self.defined_in.value if self.defined_in else None},
            "consistent": self.mismatch is None,
            "routes": [r.to_dict() for r in self.routes]}
        if self.mismatch is not None:
            data["mismatch"] = self.mismatch.to_dict()
        return data


ADAPTER_NOTES = {"available": "", "stand-in": " (stand-in adapter: not functional)",
                 "none": " (no adapter in this version: not functional)"}


def info_lines(info: Info) -> list[str]:
    """``instance info`` for people: what each route reached, as whom, and what stopped it."""
    where = f" ({info.defined_in.value})" if info.defined_in else ""
    database = _(" · database {name}").format(name=info.instance.database) if info.instance.database else ""
    lines = [_("Instance {name}{where}{database}").format(name=info.instance.name, where=where, database=database)]
    for report in info.routes:
        route = report.route
        lines.append(f"  {route.name}: {route.kind.value} {route.endpoint}{_(ADAPTER_NOTES[report.adapter])}")
        identity = report.report.identity
        if identity is not None:
            data = report.to_dict()
            tested = _("tested") if data["verified"] else _("untested")
            lines.append("    " + _("Odoo {version} ({support}, {tested}) · database {database} · user {user}").format(
                version=identity.version.reported or identity.version.series, support=data["support"],
                tested=tested, database=identity.database or _("not reported"),
                user=identity.user_id if identity.user_id is not None else "?"))
        found = [f"{c.value} {f.state.value}" for c, f in report.report.capabilities.items()]
        if found:
            lines.append("    " + " · ".join(found))
        if report.problem is not None:
            lines.append(f"    {report.problem.code.value}: {report.problem.message}")
    if not info.routes:
        lines.append("  " + _("(no route)"))
    if info.mismatch is not None:
        lines.append(f"{info.mismatch.code.value}: {info.mismatch.message}")
    elif sum(r.identified for r in info.routes) > 1:
        lines.append(_("The routes agree on the version and the database."))
    return lines


@dataclass(frozen=True)
class Listing:
    """One page of metadata, as seen by the user of one route (record rules filter silently, D6)."""

    instance: str
    route: str
    page: Page
    gate: Gate
    user_id: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {"instance": self.instance, "route": self.route, "user_id": self.user_id,
                "support": self.gate.support.value if self.gate.support else None, "verified": self.gate.verified,
                **self.page.to_dict()}


T = TypeVar("T")


@dataclass(frozen=True)
class Ran(Generic[T]):
    """What one operation answered, the gate it passed, and who the route says it is."""

    value: T
    gate: Gate
    identity: ServerIdentity | None


class Inspector:
    """The instances of one run, their sessions and their secrets. Nothing here is shared with another run."""

    def __init__(self, opened: Opened, secrets: Secrets, *, adapters: Mapping[RouteKind, Adapter] | None = None,
                 ask: Ask | None = None, interactive: bool = True, env_override: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.opened = opened
        self.secrets = secrets
        self.adapters = dict(default_adapters() if adapters is None else adapters)
        self.ask = ask
        self.interactive = interactive
        self.env_override = env_override
        self.timeout = timeout
        self._sessions: dict[str, InstanceSession] = {}

    # ------------------------------------------------------------ settings and sessions
    def trusted_for(self, name: str, scope: SettingsScope | None = None) -> bool:
        """May the routes of this instance run programs? Its workspace is trusted, or it is the user's own."""
        scope = scope or self.opened.workspace.defined_in.get(name)
        return scope is SettingsScope.GLOBAL or self.opened.workspace.trusted

    def instance(self, name: str) -> Outcome[InstanceDef]:
        found = self.opened.workspace.instances.get(name)
        if found is None:
            known = ", ".join(sorted(self.opened.workspace.instances)) or "none"
            return Outcome.failure(Problem(ErrorCode.INVALID_SETTINGS, f"no instance named {name} (known: {known})",
                                           instance=name))
        return Outcome.success(found)

    def session(self, name: str) -> InstanceSession:
        session = self._sessions.get(name)
        if session is None:
            session = InstanceSession(self.opened.workspace.instances[name], trusted=self.trusted_for(name))
            self._sessions[name] = session
        return session

    def reload(self, opened: Opened) -> None:
        """New settings: an instance whose definition or trust changed starts a new session, and forgets its
        session secrets (edited settings may point elsewhere)."""
        self.opened = opened
        for name, session in list(self._sessions.items()):
            current = opened.workspace.instances.get(name)
            if current != session.instance or self.trusted_for(name) != session.trusted:
                del self._sessions[name]
                self.secrets.forget(session.instance)

    def adapter_state(self, kind: RouteKind) -> str:
        adapter = self.adapters.get(kind)
        return "none" if adapter is None else ("available" if adapter.functional else "stand-in")

    # ------------------------------------------------------------ one route
    def _hidden_variables(self) -> frozenset[str]:
        names = {r.credential.variable for i in self.opened.workspace.instances.values() for r in i.routes
                 if r.credential.provider is CredentialProvider.ENV and r.credential.variable}
        if self.env_override:
            names.add(self.env_override)
        return frozenset(names)

    async def target(self, instance: InstanceDef, route: RouteDef) -> Outcome[Target]:
        plan = credential_plan(instance, route, interactive=self.interactive, env_override=self.env_override)
        if not plan.ok:
            return Outcome.failure(*plan.problems)
        secret = await self.secrets.get(instance, route, plan.value, self.ask if self.interactive else None)
        if not secret.ok:
            return Outcome.failure(*secret.problems)
        return Outcome.success(Target(instance, route, self.opened.root, secret.value, self.timeout,
                                      self._hidden_variables()))

    # ------------------------------------------------------------ an Odoo shell on a terminal
    def shell_routes(self) -> list[tuple[InstanceDef, RouteDef]]:
        """Every route whose settings allow Instances > Odoo shell (``"interactive": true``), in the settings'
        order; whether each may run here is ``shell_target``'s to say."""
        return [(instance, route) for instance in self.opened.workspace.instances.values() for route in instance.routes
                if route.kind in SHELL_ROUTES and route.interactive]

    async def shell_target(self, name: str, route_name: str) -> Outcome[Target]:
        """The route ready for an Odoo shell on a terminal (docs/architecture/console.md, 3.1), or why not: the
        route is a shell route, its settings say ``interactive``, and its instance is the user's own or its
        workspace is trusted. Nothing is started here."""
        found = self.instance(name)
        if not found.ok:
            return Outcome.failure(*found.problems)
        instance = found.value
        route = next((r for r in instance.routes if r.name == route_name), None)
        if route is None:
            return Outcome.failure(Problem(ErrorCode.NO_ROUTE, f"{name} has no route named {route_name}",
                                           instance=name, route=route_name))
        if route.kind not in SHELL_ROUTES:
            return Outcome.failure(Problem(ErrorCode.UNSUPPORTED, f"route {route_name} is a {route.kind.value} route: "
                                           "an Odoo shell needs odoo_shell, docker_exec or ssh",
                                           instance=name, route=route_name))
        if not route.interactive:
            return Outcome.failure(Problem(ErrorCode.UNSUPPORTED, f"route {route_name} does not allow an interactive "
                                           "Odoo shell: its settings need \"interactive\": true",
                                           instance=name, route=route_name, setting="interactive"))
        if not self.trusted_for(name):
            return Outcome.failure(Problem(ErrorCode.NOT_TRUSTED, f"route {route_name} runs a program named by the "
                                           "workspace settings: trust this workspace first",
                                           instance=name, route=route_name))
        return await self.target(instance, route)

    def _refused(self, session: InstanceSession, route: RouteDef, error: RouteError) -> Problem:
        """Record a failure on its route only, redacted; a refused session secret is asked again next time."""
        problem = self.secrets.redact_problem(error.problem)
        evidence = replace(error.evidence, detail=self.secrets.redact(error.evidence.detail),
                           ref=self.secrets.redact(error.evidence.ref))
        session.route(route.name).observe(problem, evidence)
        if problem.code is ErrorCode.AUTHENTICATION:
            self.secrets.forget(session.instance, route)
        return problem

    async def probe_route(self, session: InstanceSession, name: str) -> Problem | None:
        """``instance info`` on one route: its identity and its primary capability, or why not."""
        gate = session.require(INSTANCE_INFO, name)
        if gate.decision is Decision.REFUSE:
            return gate.problem
        rs = session.route(name)
        adapter = self.adapters.get(rs.route.kind)
        if adapter is None:
            return Problem(ErrorCode.UNSUPPORTED, f"this version of Turbodoo has no adapter for {rs.route.kind.value} "
                           "routes: the route is not functional yet", instance=session.instance.name, route=name)
        target = await self.target(session.instance, rs.route)
        if not target.ok:
            return target.problems[0]
        try:
            probe = await adapter.probe(target.value)
        except RouteError as error:
            return self._refused(session, rs.route, error)
        rs.identify(probe.identity, probe.evidence[0])
        rs.record_capability(PRIMARY[rs.route.kind], Finding(State.SUPPORTED, probe.evidence[-1:]))
        return None

    def _report(self, session: InstanceSession, name: str, problem: Problem | None) -> RouteReport:
        rs = session.route(name)
        return RouteReport(session.instance.name, rs.route, rs.report, problem, self.adapter_state(rs.route.kind))

    async def _info(self, session: InstanceSession, route: str | None, scope: SettingsScope | None) -> Outcome[Info]:
        if route is not None and route not in session.routes:
            return Outcome.failure(Problem(ErrorCode.NO_ROUTE, f"{session.instance.name} has no route named {route}",
                                           instance=session.instance.name, route=route))
        names = [route] if route is not None else list(session.routes)
        reports = []
        for name in names:
            reports.append(self._report(session, name, await self.probe_route(session, name)))
        return Outcome.success(Info(session.instance, scope, tuple(reports), session.mismatch()))

    async def info(self, name: str, route: str | None = None) -> Outcome[Info]:
        """Probe every route of ``name`` (or the one named): one report per route, and whether they agree."""
        instance = self.instance(name)
        if not instance.ok:
            return Outcome.failure(*instance.problems)
        session = self.session(name)
        return await self._info(session, route, self.opened.workspace.defined_in.get(name))

    async def test(self, instance: InstanceDef, scope: SettingsScope, route: str | None = None) -> Info:
        """Manage connections' Test: a definition that may not be saved yet, in a session of its own."""
        session = InstanceSession(instance, trusted=self.trusted_for(instance.name, scope))
        outcome = await self._info(session, route, scope)
        return outcome.value if outcome.ok else Info(instance, scope, (), outcome.problems[0])

    # ------------------------------------------------------------ metadata
    async def run(self, name: str, spec: OperationSpec, route: str | None,
                  call: Callable[[Adapter, Target], Awaitable[T]], *, confirmed: bool = False) -> Outcome[Ran[T]]:
        """One operation through the gate of its route: connect first when the route has not identified the server,
        record what the answer shows (a refusal on that route only; an attempted permission as supported).

        A change (``Decision.CONFIRM``) runs only with ``confirmed``: the user accepted its preview
        (docs/architecture/oql.md, 6.2). Without it nothing is sent."""
        instance = self.instance(name)
        if not instance.ok:
            return Outcome.failure(*instance.problems)
        session = self.session(name)
        gate = session.require(spec, route)
        if (gate.decision is Decision.REFUSE and gate.problem.code is ErrorCode.CAPABILITY_UNKNOWN
                and gate.route is not None and session.route(gate.route).identity is None):
            problem = await self.probe_route(session, gate.route)  # connect first, through that route only
            if problem is not None:
                return Outcome.failure(problem)
            gate = session.require(spec, gate.route)
        if gate.decision is Decision.REFUSE:
            return Outcome.failure(gate.problem)
        if gate.decision is Decision.CONFIRM and not confirmed:
            return Outcome.failure(Problem(ErrorCode.READ_ONLY, f"{spec.name} changes records: it runs only after "
                                           "its preview is confirmed", instance=name, route=gate.route,
                                           operation=spec.name))
        rs = session.route(gate.route)
        adapter = self.adapters.get(rs.route.kind)
        if adapter is None:
            return Outcome.failure(Problem(ErrorCode.UNSUPPORTED, f"no adapter for {rs.route.kind.value} routes",
                                           instance=name, route=gate.route, operation=spec.name))
        target = await self.target(session.instance, rs.route)
        if not target.ok:
            return Outcome.failure(*target.problems)
        try:
            value = await call(adapter, target.value)
        except RouteError as error:
            problem = self._refused(session, rs.route, error)
            if (problem.code is ErrorCode.ACCESS_DENIED and spec.permission is not None
                    and problem.model == spec.permission.model and problem.method != spec.permission.method):
                # search_count refused on the model the operation reads: its search_read would be too
                rs.record_permission(spec.permission, Finding(State.DENIED, (replace(
                    error.evidence, detail=self.secrets.redact(error.evidence.detail),
                    ref=self.secrets.redact(error.evidence.ref)),)))
            return Outcome.failure(replace(problem, operation=spec.name))
        if spec.permission is not None and gate.decision in (Decision.ATTEMPT, Decision.CONFIRM):
            rs.record_permission(spec.permission, Finding(State.SUPPORTED, (Evidence(
                EvidenceKind.PROBED, f"{spec.permission.method} on {spec.permission.model} answered",
                spec.name, now()),)))
        return Outcome.success(Ran(value, gate, rs.identity))

    async def _list(self, name: str, spec: OperationSpec, route: str | None,
                    call: Callable[[Adapter, Target], Awaitable[Page]]) -> Outcome[Listing]:
        ran = await self.run(name, spec, route, call)
        if not ran.ok:
            return Outcome.failure(*ran.problems)
        identity = ran.value.identity
        return Outcome.success(Listing(name, ran.value.gate.route, ran.value.value, ran.value.gate,
                                       identity.user_id if identity else None))

    async def models(self, name: str, route: str | None = None, offset: int = 0, limit: int = 100) -> Outcome[Listing]:
        offset, limit = bounded(offset, limit)
        return await self._list(name, LIST_MODELS, route, lambda a, t: a.models(t, offset, limit))

    async def fields(self, name: str, model: str, route: str | None = None, offset: int = 0,
                     limit: int = 100) -> Outcome[Listing]:
        offset, limit = bounded(offset, limit)
        return await self._list(name, list_fields(model), route, lambda a, t: a.fields(t, model, offset, limit))

    async def catalogue(self, name: str, spec: OperationSpec, route: str | None = None, offset: int = 0,
                        limit: int = 100) -> Outcome[Listing]:
        """``ir.model`` with the modules owning each model, through ``spec``'s gate (turbodoo.services.livemodels)."""
        offset, limit = bounded(offset, limit)
        return await self._list(name, spec, route, lambda a, t: a.catalogue(t, offset, limit))

    async def field_modules(self, name: str, model: str, spec: OperationSpec, route: str | None = None,
                            offset: int = 0, limit: int = 100) -> Outcome[Listing]:
        """One model's ``ir.model.fields`` with the modules owning each field, through ``spec``'s gate."""
        offset, limit = bounded(offset, limit)
        return await self._list(name, spec, route, lambda a, t: a.field_modules(t, model, offset, limit))

    async def modules(self, name: str, route: str | None = None, offset: int = 0,
                      limit: int = 100) -> Outcome[Listing]:
        offset, limit = bounded(offset, limit)
        return await self._list(name, LIST_MODULES, route, lambda a, t: a.modules(t, offset, limit))
