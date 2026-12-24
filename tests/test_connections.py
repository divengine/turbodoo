# SPDX-License-Identifier: GPL-3.0-or-later
"""Credential providers, the inspector of one run and Instances > Manage connections (#11), with stand-in
adapters only: no network, no program, no Odoo. Secrets never reach settings, problems, notices or logs."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from helpers import wait_for
from turbodoo.core.capabilities import Evidence, EvidenceKind, PermissionKey, ServerIdentity, State
from turbodoo.core.instances import CredentialPlan, CredentialProvider, RouteKind, credential_plan, parse_instance
from turbodoo.core.problems import ErrorCode
from turbodoo.core.versions import OdooVersion
from turbodoo.core.workspace import SettingsScope
from turbodoo.services import credentials
from turbodoo.services import settings as store
from turbodoo.services.credentials import Secrets
from turbodoo.services.instances import Inspector, info_lines
from turbodoo.services.routes import Adapter, Page, Probe, Target, fail, now

SECRET = "s3cr3t-key-0123456789"
W, G = SettingsScope.WORKSPACE, SettingsScope.GLOBAL


class FakeKeyring:
    """A secure store in memory, shaped like the keyring package."""

    class Backend:
        priority = 5

    def __init__(self, backend=None) -> None:
        self.data: dict[tuple[str, str], str] = {}
        self.backend = backend or FakeKeyring.Backend()

    def get_keyring(self):
        return self.backend

    def set_password(self, service, user, secret):
        self.data[service, user] = secret

    def get_password(self, service, user):
        return self.data.get((service, user))


class FakeAdapter(Adapter):
    """A stand-in route: records the secrets it was given, answers as told."""

    functional = False

    def __init__(self, kind: RouteKind = RouteKind.JSON2, *, user_id: int = 2, failure=None, denied=False) -> None:
        self.kind = kind
        self.user_id = user_id
        self.failure = failure  # (ErrorCode, message): the probe fails so
        self.denied = denied    # models: access denied
        self.seen: list[str | None] = []

    async def probe(self, target: Target) -> Probe:
        self.seen.append(target.secret)
        if self.failure is not None:
            raise fail(target, self.failure[0], self.failure[1], ref="fake 401")
        return Probe(ServerIdentity(OdooVersion(19, 0, "19.0"), target.instance.database, self.user_id),
                     (Evidence(EvidenceKind.PROBED, "fake version", "fake", now()),
                      Evidence(EvidenceKind.PROBED, "fake call", "fake", now())))

    async def models(self, target: Target, offset: int, limit: int) -> Page:
        if self.denied:
            raise fail(target, ErrorCode.ACCESS_DENIED, "not for you", model="ir.model", method="search_read")
        return Page(({"model": "res.partner", "name": "Contact"},), offset, limit, 1)


def instance(name="staging", database="acme", **route):
    data = {"database": database, "routes": [{"name": "api", "kind": "json2", "url": "https://erp.example.com",
                                              **route}]}
    return parse_instance(name, data).value


def opened_with(tmp_path: Path, instances: dict, *, trusted: bool = False) -> store.Opened:
    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True, exist_ok=True)
    (root / ".turbodoo" / "settings.json").write_text(json.dumps({"schema": 1, "instances": instances}))
    if trusted:
        store.trust(root)
    return store.open_run(root).value


async def no_prompt(instance, route):
    raise AssertionError("no prompt expected")


# ---------------------------------------------------------------- providers: one each, no fallback
async def test_env_reads_only_the_variable_it_names():
    staging = instance(credential={"provider": "env", "variable": "ACME_KEY"})
    plan = credential_plan(staging, staging.routes[0], interactive=False).value
    secrets = Secrets(environ={"ACME_KEY": SECRET, "OTHER": "x"})
    assert (await secrets.get(staging, staging.routes[0], plan)).value == SECRET
    missing = await Secrets(environ={"OTHER": "x"}).get(staging, staging.routes[0], plan)
    assert missing.problems[0].code is ErrorCode.CREDENTIAL_UNAVAILABLE and "ACME_KEY" in missing.problems[0].message


async def test_session_asks_once_per_instance_and_route_and_never_in_automation():
    asked = []

    async def ask(i, r):
        asked.append((i.name, r.name))
        return SECRET

    a, b = instance("staging"), instance("other")  # the same server and account: still two secrets
    secrets = Secrets(environ={})
    plan = CredentialPlan(CredentialProvider.SESSION)
    assert (await secrets.get(a, a.routes[0], plan, ask)).value == SECRET
    assert (await secrets.get(a, a.routes[0], plan, ask)).value == SECRET
    assert (await secrets.get(b, b.routes[0], plan, ask)).value == SECRET
    assert asked == [("staging", "api"), ("other", "api")]
    secrets.forget(a)
    assert not secrets.has_session(a, a.routes[0]) and secrets.has_session(b, b.routes[0])

    async def cancelled(i, r):
        return None

    assert not (await Secrets().get(a, a.routes[0], plan, cancelled)).ok
    assert (await Secrets().get(a, a.routes[0], plan)).problems[0].code is ErrorCode.CREDENTIAL_UNAVAILABLE


async def test_the_os_store_without_keyring_says_so_and_falls_back_to_nothing(monkeypatch):
    monkeypatch.setattr(credentials, "keyring_module", lambda: None)
    staging = instance(credential={"provider": "os_store", "account": "admin"})
    plan = credential_plan(staging, staging.routes[0], interactive=True).value
    secrets = Secrets(environ={"TURBODOO_API_KEY": SECRET})  # present, and never read
    outcome = await secrets.get(staging, staging.routes[0], plan, no_prompt)
    assert not outcome.ok and "turbodoo[keyring]" in outcome.problems[0].message
    assert secrets.store(staging, staging.routes[0], SECRET).code is ErrorCode.CREDENTIAL_UNAVAILABLE


@pytest.mark.parametrize("module, name", [("keyrings.alt.file", "PlaintextKeyring"),
                                          ("keyring.backends.fail", "Keyring")])
async def test_an_insecure_backend_is_refused(module, name):
    backend = type(name, (), {"priority": 1, "__module__": module})()
    secrets = Secrets(keyring=FakeKeyring(backend))
    staging = instance(credential={"provider": "os_store", "account": "admin"})
    assert not secrets.store_state().available and "plain file" in secrets.store_state().detail
    assert secrets.store(staging, staging.routes[0], SECRET) is not None


async def test_the_os_store_keeps_a_secret_under_its_own_slot_only():
    ring = FakeKeyring()
    secrets = Secrets(keyring=ring)
    staging = instance(credential={"provider": "os_store", "account": "admin"})
    assert secrets.store(staging, staging.routes[0], SECRET) is None
    assert list(ring.data) == [("turbodoo", "turbodoo/json2/https://erp.example.com/acme/admin")]
    plan = credential_plan(staging, staging.routes[0], interactive=False).value
    assert (await secrets.get(staging, staging.routes[0], plan)).value == SECRET
    elsewhere = instance(url="https://evil.example.net", credential={"provider": "os_store", "account": "admin"})
    plan = credential_plan(elsewhere, elsewhere.routes[0], interactive=False).value
    assert "no secret is stored" in (await secrets.get(elsewhere, elsewhere.routes[0], plan)).problems[0].message


async def test_the_vault_is_planned_not_served_by_another_provider():
    staging = instance(credential={"provider": "vault"})
    plan = credential_plan(staging, staging.routes[0], interactive=True).value
    outcome = await Secrets(keyring=FakeKeyring(), environ={"X": SECRET}).get(staging, staging.routes[0], plan)
    assert "vault is planned" in outcome.problems[0].message


# ---------------------------------------------------------------- the inspector of one run
async def test_a_probe_through_a_stand_in_is_labelled_and_redacted(tmp_path: Path, caplog):
    caplog.set_level(logging.DEBUG)
    opened = opened_with(tmp_path, {"staging": {"database": "acme", "routes": [
        {"name": "api", "kind": "json2", "url": "https://erp.example.com"}]}})
    secrets = Secrets(environ={})
    secrets.remember(opened.workspace.instances["staging"], opened.workspace.instances["staging"].routes[0], SECRET)
    leaky = FakeAdapter(failure=(ErrorCode.AUTHENTICATION, f"Invalid apikey {SECRET}"))
    inspector = Inspector(opened, secrets, adapters={RouteKind.JSON2: leaky}, ask=no_prompt)
    info = (await inspector.info("staging")).value
    report = info.routes[0]
    assert leaky.seen == [SECRET] and report.adapter == "stand-in"
    assert report.problem.code is ErrorCode.AUTHENTICATION and SECRET not in json.dumps(info.to_dict())
    assert SECRET not in "\n".join(info_lines(info)) and "not functional" in "\n".join(info_lines(info))
    assert SECRET not in caplog.text
    assert not secrets.has_session(opened.workspace.instances["staging"], report.route)  # refused: asked again


async def test_a_denial_stays_on_its_route_and_never_moves_to_another(tmp_path: Path):
    opened = opened_with(tmp_path, {"dev": {"database": "acme", "routes": [
        {"name": "api", "kind": "json2", "url": "http://localhost:8069", "credential": {"provider": "env",
                                                                                         "variable": "K"}},
        {"name": "api2", "kind": "json2", "url": "http://localhost:8070", "credential": {"provider": "env",
                                                                                          "variable": "K"}}]}})
    api, api2 = FakeAdapter(denied=True), FakeAdapter()
    inspector = Inspector(opened, Secrets(environ={"K": SECRET}), adapters={RouteKind.JSON2: api}, ask=no_prompt)
    denied = await inspector.models("dev")
    assert denied.problems[0].code is ErrorCode.ACCESS_DENIED and denied.problems[0].route == "api"
    session = inspector.session("dev")
    assert session.route("api").report.permission(PermissionKey("ir.model", "search_read")).state is State.DENIED
    assert session.route("api2").identity is None  # never tried behind the user's back
    inspector.adapters[RouteKind.JSON2] = api2
    listed = await inspector.models("dev", route="api2")
    assert listed.ok and listed.value.route == "api2" and listed.value.page.items[0]["model"] == "res.partner"
    assert session.route("api2").report.permission(PermissionKey("ir.model", "search_read")).state is State.SUPPORTED


async def test_shell_routes_need_trust_unless_the_instance_is_the_users_own(tmp_path: Path):
    shell = {"database": "acme", "routes": [{"name": "shell", "kind": "docker_exec", "container": "odoo-1"}]}
    opened = opened_with(tmp_path, {"dev": shell})
    adapter = FakeAdapter(RouteKind.DOCKER_EXEC)
    inspector = Inspector(opened, Secrets(), adapters={RouteKind.DOCKER_EXEC: adapter}, ask=no_prompt)
    assert (await inspector.info("dev")).value.routes[0].problem.code is ErrorCode.NOT_TRUSTED and not adapter.seen
    store.save_instance(opened, parse_instance("mine", shell).value, G)
    inspector.reload(store.open_run(opened.root).value)
    assert (await inspector.info("mine")).value.routes[0].problem is None  # the user's global instance
    inspector.reload(opened_with(tmp_path, {"dev": shell}, trusted=True))
    assert (await inspector.info("dev")).value.routes[0].identified


async def test_a_kind_without_an_adapter_is_not_functional(tmp_path: Path):
    opened = opened_with(tmp_path, {"dev": {"routes": [{"name": "api", "kind": "json2",
                                                        "url": "http://localhost:8069"}]}})
    info = (await Inspector(opened, Secrets(), adapters={}, ask=no_prompt).info("dev")).value
    assert info.routes[0].problem.code is ErrorCode.UNSUPPORTED and "not functional" in info.routes[0].problem.message


# ---------------------------------------------------------------- the interface
async def dialog_of(pilot, app, cls, previous=None):
    await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), cls)
                   and app.screen.dialog is not previous and app.screen.dialog.is_mounted, what=cls.__name__)
    return app.screen.dialog


@pytest.mark.timeout(90)
async def test_manage_connections_adds_tests_saves_and_moves_an_instance(tmp_path: Path):
    from textual_vision.constants import Command

    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.connections import (
        CM_CONN_ADD,
        CM_CONN_EDIT,
        CM_CONN_REMOVE,
        CM_CONN_TEST,
        CM_CONNECTIONS,
        CM_ROUTE_ADD,
        CM_SECRET,
        ConnectionsDialog,
        InstanceDialog,
        RouteDialog,
        SecretDialog,
    )
    from turbodoo.tui.dialogs import MessageBox

    folder = (tmp_path / "acme").resolve()
    folder.mkdir()
    store.init_workspace(folder)
    fake = FakeAdapter()
    app = TurbodooApp(folder)
    app.route_adapters = {RouteKind.JSON2: fake}
    notices: list[str] = []
    original = app.notify
    app.notify = lambda message, **kw: notices.append(str(message)) or original(message, **kw)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: app.opened is not None and app.opened.root == folder, what="the workspace")
        app.run_command(CM_CONNECTIONS)
        connections = await dialog_of(pilot, app, ConnectionsDialog)
        connections.end_modal(CM_CONN_ADD)
        editor = await dialog_of(pilot, app, InstanceDialog)
        editor.name_line.data = "staging"
        editor.database_line.data = "acme"
        editor.end_modal(CM_ROUTE_ADD)
        route = await dialog_of(pilot, app, RouteDialog)
        route.lines["url"].data = "http://odoo:8069"  # not loopback: refused until the risk is accepted
        route.end_modal(Command.OK)
        assert "insecure_http" in str(route.hint.render())
        route.lines["url"].data = "https://erp.example.com"
        route.account_line.data = "admin"
        route.end_modal(CM_SECRET)
        secret = await dialog_of(pilot, app, SecretDialog)
        assert secret.line.password and "https://erp.example.com" in secret.text and "acme" in secret.text
        secret.line.data = SECRET
        secret.end_modal(Command.OK)
        route = await dialog_of(pilot, app, RouteDialog, route)
        route.end_modal(Command.OK)
        editor = await dialog_of(pilot, app, InstanceDialog, editor)
        assert editor.draft["routes"][0]["url"] == "https://erp.example.com"
        editor.end_modal(CM_CONN_TEST)  # before anything is saved
        box = await dialog_of(pilot, app, MessageBox)
        assert "Odoo 19.0" in box._text and "not functional" in box._text and fake.seen == [SECRET]
        box.end_modal(Command.OK)
        editor = await dialog_of(pilot, app, InstanceDialog, editor)
        editor.end_modal(Command.OK)
        connections = await dialog_of(pilot, app, ConnectionsDialog, connections)
        assert connections.names == ["staging"]
        saved = store.workspace_file(folder).read_text()
        assert json.loads(saved)["instances"]["staging"]["routes"][0]["credential"] == {"provider": "session",
                                                                                         "account": "admin"}
        connections.end_modal(CM_CONN_TEST)
        box = await dialog_of(pilot, app, MessageBox)
        assert "user 2" in box._text
        box.end_modal(Command.OK)
        connections = await dialog_of(pilot, app, ConnectionsDialog, connections)
        connections.end_modal(CM_CONN_EDIT)  # moved to the global settings
        editor = await dialog_of(pilot, app, InstanceDialog, editor)
        editor.scope.value = 2
        editor.end_modal(Command.OK)
        connections = await dialog_of(pilot, app, ConnectionsDialog, connections)
        assert app.opened.workspace.defined_in == {"staging": G}
        assert "staging" not in json.loads(store.workspace_file(folder).read_text()).get("instances", {})
        connections.end_modal(CM_CONN_REMOVE)
        question = await dialog_of(pilot, app, MessageBox)
        question.end_modal(Command.YES)
        connections = await dialog_of(pilot, app, ConnectionsDialog, connections)
        assert connections.names == []
        connections.end_modal(Command.CANCEL)
        await wait_for(pilot, lambda: not isinstance(getattr(app.screen, "dialog", None), ConnectionsDialog),
                       what="closed")
    for path in (store.workspace_file(folder), store.global_path()):
        assert SECRET not in path.read_text()
    assert notices and not any(SECRET in n for n in notices)


@pytest.mark.timeout(60)
async def test_two_instances_on_one_server_never_share_a_session_secret(tmp_path: Path):
    from textual_vision.constants import Command

    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.connections import SecretDialog

    route = {"name": "api", "kind": "json2", "url": "https://erp.example.com", "credential": {"account": "admin"}}
    folder = (tmp_path / "ws").resolve()
    opened_with(tmp_path, {"left": {"database": "acme", "routes": [route]},
                           "right": {"database": "acme", "routes": [route]}})
    fake = FakeAdapter()
    app = TurbodooApp(folder)
    app.route_adapters = {RouteKind.JSON2: fake}
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: app.opened is not None, what="the workspace")
        inspector = app.inspector()
        task = app.run_worker(inspector.info("left"))
        prompt = await dialog_of(pilot, app, SecretDialog)
        assert "instance left" in prompt.text
        prompt.line.data = "left-secret"
        prompt.end_modal(Command.OK)
        await task.wait()
        task = app.run_worker(inspector.info("right"))
        prompt = await dialog_of(pilot, app, SecretDialog, prompt)  # asked again: not the left one's
        prompt.line.data = "right-secret"
        prompt.end_modal(Command.OK)
        await task.wait()
        assert fake.seen == ["left-secret", "right-secret"]
        assert inspector.session("left") is not inspector.session("right")


def test_the_route_dialog_writes_interactive_only_for_a_shell_route_whose_box_is_ticked():
    from turbodoo.tui.connections import RouteDialog

    shell = RouteDialog({"name": "box", "kind": "docker_exec", "container": "acme-odoo-1", "interactive": True},
                        "acme", set())
    assert shell.interactive.value == 1 and shell.data()["interactive"] is True
    route, problems = shell.route()
    assert problems == [] and route.interactive
    shell.interactive.value = 0
    assert "interactive" not in shell.data()
    http = RouteDialog({"name": "api", "kind": "json2", "url": "https://erp.example.com"}, "acme", set())
    http.interactive.value = 1  # hidden for an HTTP route, and never written for one
    assert "interactive" not in http.data()


def test_the_route_dialog_keeps_writes_on_a_json2_route_only():
    from turbodoo.tui.connections import RouteDialog

    http = RouteDialog({"name": "api", "kind": "json2", "url": "https://erp.example.com", "writes": True}, "acme",
                       set())
    assert http.writes.value == 1 and http.data()["writes"] is True  # editing the route keeps it
    route, problems = http.route()
    assert problems == [] and route.writes
    http.writes.value = 0
    assert "writes" not in http.data()
    shell = RouteDialog({"name": "box", "kind": "docker_exec", "container": "acme-odoo-1"}, "acme", set())
    shell.writes.value = 1  # hidden for a shell route, and never written for one
    assert "writes" not in shell.data()
