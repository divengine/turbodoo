# SPDX-License-Identifier: GPL-3.0-or-later
"""The workspace, instance and route contract, played through the scenarios of
docs/architecture/targets-and-capabilities.md, section 10. Everything is synthetic: no network, no program, no Odoo."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import PurePosixPath

from turbodoo.core.capabilities import Capability, Evidence, EvidenceKind, Finding, PermissionKey, ServerIdentity, State
from turbodoo.core.instances import SHELL_ROUTES, RouteKind, credential_plan, parse_instance
from turbodoo.core.problems import ErrorCode, Problem
from turbodoo.core.sessions import (
    INSTANCE_INFO,
    LIST_MODELS,
    LIST_MODULES,
    SCAN_ADDONS,
    Decision,
    InstanceSession,
    OperationSpec,
    Resource,
    SourceSession,
    list_fields,
)
from turbodoo.core.versions import OdooVersion, SupportLevel
from test_workspace import G, load
from turbodoo.core.workspace import open_workspace

T0 = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
MODULES = PermissionKey("ir.module.module", "search_read")


def probed(detail: str, ref: str = "") -> Evidence:
    return Evidence(EvidenceKind.PROBED, detail, ref=ref, observed_at=T0)


def error(ref: str, detail: str = "the server refused") -> Evidence:
    return Evidence(EvidenceKind.ERROR, detail, ref=ref, observed_at=T0)


def v(series: str) -> OdooVersion:
    major, minor = series.split(".")
    return OdooVersion(int(major), int(minor), series)


def connect(session: InstanceSession, route: str, series: str, *, user_id: int, database: str | None = None,
            works: bool = True) -> None:
    """What `instance info` does through one route (the adapters are #6 and #12)."""
    rs = session.route(route)
    rs.identify(ServerIdentity(v(series), database, user_id), probed("answered", f"{route}: version"))
    if works:
        primary = Capability.API_JSON2 if rs.route.kind.value == "json2" else Capability.ODOO_SHELL
        rs.record_capability(primary, Finding(State.SUPPORTED, (probed("an authenticated call succeeded"),)))


def docker(*, trusted: bool = True) -> InstanceSession:
    """Scenario W2: one Odoo 19 in docker compose, reached through JSON-2 and through `docker compose exec`."""
    workspace = load("docker-compose/.turbodoo/settings.json")
    return InstanceSession(workspace.instances["dev"], trusted=trusted)


def remote(name: str = "staging", **data) -> InstanceSession:
    instance = parse_instance(name, {"database": "acme", "routes": [
        {"name": "api", "kind": "json2", "url": "https://erp.example.com"}], **data}).value
    return InstanceSession(instance, trusted=False)


# ---------------------------------------------------------------- W1: a local addons workspace, no Odoo
def test_w1_sources_are_resources_without_any_instance():
    settings = load("local-addons/.turbodoo/settings.json")
    workspace = open_workspace(PurePosixPath("/home/dev/acme-addons"), settings).value
    assert workspace.instances == {} and set(workspace.sources) == {"custom", "oca-web"}
    session = SourceSession(workspace.sources["custom"])
    assert session.require(SCAN_ADDONS).problem.code is ErrorCode.CAPABILITY_UNKNOWN  # until the folder is read (#5)
    session.record_capability(Capability.SOURCE_READ, Finding(State.SUPPORTED, (probed("the folder was listed"),)))
    assert session.require(SCAN_ADDONS).decision is Decision.ALLOW
    assert session.require(INSTANCE_INFO).problem.code is ErrorCode.UNSUPPORTED
    assert set(session.report.to_dict()["capabilities"]) == {"source.read"}  # nothing about servers


def test_w1_an_instance_operation_never_runs_on_a_source():
    assert docker().require(SCAN_ADDONS).problem.code is ErrorCode.UNSUPPORTED


def test_sources_and_instances_may_be_associated_without_needing_each_other():
    assert docker().instance.sources == ("custom",)
    assert remote().instance.sources == ()


# ---------------------------------------------------------------- W2: docker compose, API and shell
def test_w2_each_route_has_its_own_report():
    session = docker()
    connect(session, "api", "19.0", user_id=2)
    connect(session, "shell", "19.0", user_id=1, database="acme_dev")
    api, shell = session.route("api").report, session.route("shell").report
    assert set(api.to_dict()["capabilities"]) == {"server.version", "api.json2", "records.write"}
    assert set(shell.to_dict()["capabilities"]) == {"server.version", "odoo.shell", "records.write"}
    assert (api.identity.user_id, shell.identity.user_id) == (2, 1)  # another route is another user


def test_w2_an_untrusted_workspace_cannot_run_the_shell_route_but_the_api_works():
    session = docker(trusted=False)
    gate = session.require(INSTANCE_INFO, route="shell")
    assert gate.problem.code is ErrorCode.NOT_TRUSTED and gate.problem.route == "shell"
    assert session.require(INSTANCE_INFO, route="api").decision is Decision.ALLOW


def test_w2_the_first_route_in_the_users_order_runs_and_a_denial_never_falls_back():
    session = docker()
    connect(session, "api", "19.0", user_id=2)
    connect(session, "shell", "19.0", user_id=1, database="acme_dev")
    gate = session.require(LIST_MODULES)
    assert (gate.decision, gate.route) == (Decision.ATTEMPT, "api")
    session.route("api").observe(Problem(ErrorCode.ACCESS_DENIED, "no", model="ir.module.module",
                                         method="search_read"), error("odoo.exceptions.AccessError"))
    gate = session.require(LIST_MODULES)
    assert gate.decision is Decision.REFUSE and gate.problem.code is ErrorCode.ACCESS_DENIED
    assert gate.problem.route == "api"  # refused: the shell's superuser is not tried behind the user's back
    explicit = session.require(LIST_MODULES, route="shell")
    assert (explicit.decision, explicit.route) == (Decision.ATTEMPT, "shell")
    assert session.route("shell").report.permission(MODULES).state is State.UNKNOWN  # the denial stayed on api


def test_w2_an_operation_only_some_routes_can_run():
    session = docker()
    connect(session, "shell", "19.0", user_id=1, database="acme_dev")
    assert session.require(LIST_MODELS, route="shell").problem.code is ErrorCode.UNSUPPORTED
    assert session.require(LIST_MODELS, route="nope").problem.code is ErrorCode.NO_ROUTE
    shell_only = InstanceSession(parse_instance("box", {"database": "d", "routes": [
        {"name": "shell", "kind": "docker_exec", "container": "c"}]}).value, trusted=True)
    gate = shell_only.require(LIST_MODELS)
    assert gate.problem.code is ErrorCode.NO_ROUTE and "json2" in gate.problem.message


def test_w2_a_refused_api_key_ends_what_the_api_route_knew_only():
    session = docker()
    connect(session, "api", "19.0", user_id=2)
    connect(session, "shell", "19.0", user_id=1, database="acme_dev")
    shell_before = session.route("shell").report
    session.route("api").observe(Problem(ErrorCode.AUTHENTICATION, "Invalid apikey"), error("401"))
    assert session.route("api").identity is None and session.route("api").generation == 1
    assert session.route("api").last_invalidation == "the credential was refused"
    assert session.route("shell").report == shell_before


def test_w2_routes_that_disagree_are_not_the_same_instance():
    session = docker()
    connect(session, "api", "19.0", user_id=2)
    connect(session, "shell", "18.0", user_id=1, database="acme_dev")
    gate = session.require(LIST_MODULES, route="shell")
    assert gate.problem.code is ErrorCode.IDENTITY_MISMATCH and "versions" in gate.problem.message
    assert session.require(INSTANCE_INFO, route="shell").decision is Decision.ALLOW  # it can still be inspected


def test_w2_a_route_on_another_database_is_refused():
    session = docker()
    connect(session, "shell", "19.0", user_id=1, database="acme_test")
    gate = session.require(LIST_MODULES, route="shell")
    assert gate.problem.code is ErrorCode.IDENTITY_MISMATCH and "not acme_dev" in gate.problem.message


# ---------------------------------------------------------------- W3: Commander, two remote instances
def commander() -> tuple[InstanceSession, InstanceSession]:
    user = load("commander/global-settings.json", G)
    workspace = open_workspace(PurePosixPath("/home/dev/work/acme-upgrade"),
                               load("commander/.turbodoo/settings.json"), user).value
    left = InstanceSession(workspace.instances["staging"], trusted=workspace.trusted)
    right = InstanceSession(workspace.instances["production"], trusted=workspace.trusted)
    connect(left, "api", "20.0", user_id=7)
    connect(right, "api", "19.0", user_id=31)
    return left, right


def test_w3_two_instances_are_two_independent_sessions():
    left, right = commander()
    assert left.require(LIST_MODULES).decision is Decision.ATTEMPT
    assert right.require(LIST_MODULES).decision is Decision.ATTEMPT
    right.route("api").observe(Problem(ErrorCode.ACCESS_DENIED, "no", model="ir.module.module",
                                       method="search_read"), error("odoo.exceptions.AccessError"))
    assert right.require(LIST_MODULES).decision is Decision.REFUSE
    assert left.require(LIST_MODULES).decision is Decision.ATTEMPT  # nothing crosses to the other side
    left.route("api").observe(Problem(ErrorCode.AUTHENTICATION, "Invalid apikey"), error("401"))
    assert right.route("api").identity is not None


def test_w3_each_side_has_its_own_credential():
    left, right = commander()
    a = credential_plan(left.instance, left.instance.route("api"), interactive=True).value
    b = credential_plan(right.instance, right.instance.route("api"), interactive=True).value
    assert a.provider.value == "session" and b.provider.value == "os_store"
    assert b.slot == "turbodoo/json2/https://erp.example.com/acme/readonly-bot"


def test_w3_the_staging_ssh_route_needs_its_own_probe():
    left, _ = commander()
    gate = left.require(LIST_MODULES, route="ssh")
    assert gate.problem.code is ErrorCode.CAPABILITY_UNKNOWN  # the API's success says nothing about ssh


# ---------------------------------------------------------------- versions: capabilities, not a blanket policy
def test_odoo_18_has_no_json2_by_documentation():
    session = remote()
    connect(session, "api", "18.0", user_id=2, works=False)
    finding = session.route("api").report.capability(Capability.API_JSON2)
    assert finding.state is State.UNSUPPORTED and finding.evidence[0].ref == "D1"
    gate = session.require(LIST_MODELS)
    assert gate.problem.code is ErrorCode.UNSUPPORTED and gate.support is SupportLevel.PLANNED


def test_an_untested_version_runs_what_its_route_was_shown_to_do():
    newer = remote()
    connect(newer, "api", "21.0", user_id=2)
    gate = newer.require(LIST_MODELS)
    assert gate.decision is Decision.ATTEMPT and gate.support is SupportLevel.UNTESTED and not gate.verified
    older = InstanceSession(parse_instance("old", {"database": "d", "routes": [
        {"name": "shell", "kind": "odoo_shell", "odoo_bin": "odoo/odoo-bin"}]}).value, trusted=True)
    connect(older, "shell", "17.0", user_id=1, database="d")
    assert older.require(LIST_MODULES).decision is Decision.ATTEMPT  # Odoo 17 through a shell is not refused


def test_nothing_is_claimed_as_verified_yet():
    session = remote()
    connect(session, "api", "19.0", user_id=2)
    gate = session.require(LIST_MODELS)
    assert gate.support is SupportLevel.INITIAL_TARGET and not gate.verified


# ---------------------------------------------------------------- API scenarios kept from the first contract
def test_nothing_runs_before_the_route_identified_the_server():
    session = remote()
    assert session.require(INSTANCE_INFO).decision is Decision.ALLOW  # the operation that identifies it
    assert "connect first" in session.require(LIST_MODELS).problem.message


def test_documented_json2_is_not_yet_supported():
    session = remote()
    connect(session, "api", "20.0", user_id=7, works=False)
    finding = session.route("api").report.capability(Capability.API_JSON2)
    assert finding.state is State.UNKNOWN and finding.evidence[0].kind is EvidenceKind.DOCUMENTED
    problem = session.require(LIST_MODELS).problem
    assert problem.code is ErrorCode.CAPABILITY_UNKNOWN and problem.to_dict()["evidence"][0]["ref"] == "D1"


def test_a_limited_user_denial_says_nothing_about_other_models():
    session = remote()
    connect(session, "api", "20.0", user_id=7)
    session.route("api").observe(Problem(ErrorCode.ACCESS_DENIED, "no", model="ir.model", method="search_read"),
                                 error("odoo.exceptions.AccessError"))
    assert session.route("api").report.capability(Capability.API_JSON2).state is State.SUPPORTED
    assert session.require(LIST_MODELS).problem.code is ErrorCode.ACCESS_DENIED
    assert session.require(list_fields("res.partner")).decision is Decision.ATTEMPT
    session.route("api").record_permission(MODULES, Finding(State.SUPPORTED, (probed("the read succeeded"),)))
    assert session.require(LIST_MODULES).decision is Decision.ALLOW


def test_a_plan_without_the_api_stays_unknown_and_refuses():
    session = remote()
    connect(session, "api", "19.0", user_id=2, works=False)
    session.route("api").observe(Problem(ErrorCode.API_UNAVAILABLE, "no JSON-2 answer", capability="api.json2"),
                                 error("POST /json/2/res.users/context_get 403"))
    finding = session.route("api").report.capability(Capability.API_JSON2)
    assert finding.state is State.UNKNOWN and finding.evidence[0].kind is EvidenceKind.ERROR
    assert session.require(LIST_MODELS).decision is Decision.REFUSE
    assert session.require(INSTANCE_INFO).decision is Decision.ALLOW


def test_refresh_starts_every_route_again():
    session = docker()
    connect(session, "api", "19.0", user_id=2)
    connect(session, "shell", "19.0", user_id=1, database="acme_dev")
    session.refresh()
    assert all(r.identity is None and r.generation == 1 for r in session.routes.values())


def test_a_different_identity_starts_a_new_generation():
    session = remote()
    connect(session, "api", "19.0", user_id=7)
    api = session.route("api")
    api.record_permission(MODULES, Finding(State.SUPPORTED, (probed("ok"),)))
    api.identify(ServerIdentity(v("19.0"), None, 8), probed("another user"))
    assert api.generation == 1 and not api.report.permissions
    api.identify(ServerIdentity(v("19.0"), None, 8), probed("again"))
    assert api.generation == 1


def test_network_errors_change_nothing():
    session = remote()
    connect(session, "api", "20.0", user_id=7)
    before = session.route("api").report
    session.route("api").observe(Problem(ErrorCode.NETWORK, "timed out"), error("timeout"))
    assert session.route("api").report == before


# ---------------------------------------------------------------- changes (docs/architecture/oql.md, 6.1 and 6.2)
WRITE = OperationSpec("oql.change", routes=(RouteKind.JSON2, *sorted(SHELL_ROUTES, key=lambda k: k.value)),
                      permission=PermissionKey("res.partner", "write"), mutating=True)


def writable(*, trusted: bool = True, writes: bool = True) -> InstanceSession:
    instance = parse_instance("staging", {"database": "acme", "routes": [
        {"name": "api", "kind": "json2", "url": "https://erp.example.com", "writes": writes}]}).value
    session = InstanceSession(instance, trusted=trusted)
    connect(session, "api", "19.0", user_id=7)
    return session


def test_changes_are_refused_on_routes_without_writes():
    session = remote()
    connect(session, "api", "19.0", user_id=7)
    gate = session.require(WRITE)
    assert gate.problem.code is ErrorCode.READ_ONLY and gate.problem.capability == "records.write"
    assert session.route("api").report.capability(Capability.RECORDS_WRITE).state is State.UNSUPPORTED
    assert writable(writes=False).require(WRITE).problem.code is ErrorCode.READ_ONLY


def test_shell_routes_and_sources_never_change_anything():
    session = docker()
    connect(session, "shell", "19.0", user_id=1)
    assert session.require(WRITE, "shell").problem.code is ErrorCode.READ_ONLY
    workspace = open_workspace(PurePosixPath("/home/dev/acme-addons"), load("local-addons/.turbodoo/settings.json"))
    source = SourceSession(workspace.value.sources["custom"])
    assert source.require(replace(WRITE, on=Resource.SOURCE)).problem.code is ErrorCode.READ_ONLY


def test_a_route_with_writes_asks_for_a_confirmation_never_allows():
    session = writable()
    assert session.route("api").report.capability(Capability.RECORDS_WRITE).state is State.SUPPORTED
    assert session.require(WRITE).decision is Decision.CONFIRM
    session.route("api").record_permission(WRITE.permission, Finding(State.SUPPORTED, (probed("written"),)))
    assert session.require(WRITE).decision is Decision.CONFIRM  # a past success is not a confirmation


def test_writes_need_a_trusted_workspace_or_the_users_own_instance():
    assert writable(trusted=False).require(WRITE).problem.code is ErrorCode.NOT_TRUSTED


def test_a_change_the_server_refused_is_refused_before_a_call():
    session = writable()
    session.route("api").record_permission(WRITE.permission, Finding(State.DENIED, (error("403 AccessError"),)))
    assert session.require(WRITE).problem.code is ErrorCode.ACCESS_DENIED


def test_a_change_still_waits_for_the_route_to_identify_the_server():
    instance = parse_instance("staging", {"routes": [
        {"name": "api", "kind": "json2", "url": "https://erp.example.com", "writes": True}]}).value
    assert InstanceSession(instance, trusted=True).require(WRITE).problem.code is ErrorCode.CAPABILITY_UNKNOWN


def test_the_report_names_its_scope_and_never_a_credential():
    session = remote()
    connect(session, "api", "20.0", user_id=7)
    data = json.loads(json.dumps(session.route("api").report.to_dict()))
    assert data["scope"] == {"resource": "route", "name": "api", "locator": "https://erp.example.com",
                             "instance": "staging", "kind": "json2", "database": "acme"}
    assert data["server"] == {"version": "20.0", "series": "20.0", "database": None, "user_id": 7}
    assert data["capabilities"]["api.json2"]["evidence"][0]["observed_at"] == "2026-11-28T12:00:00+00:00"
    assert "session" not in json.dumps(data["scope"])
