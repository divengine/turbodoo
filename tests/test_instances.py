# SPDX-License-Identifier: GPL-3.0-or-later
"""Instances and their routes as settings: validation, transport trust, credential providers, no secret ever kept."""

from __future__ import annotations

import pytest

from turbodoo.core.instances import (
    CredentialProvider,
    CredentialRef,
    InstanceDef,
    credential_plan,
    parse_instance,
    secret_slot,
)
from turbodoo.core.problems import ErrorCode


def ok(data: dict, name: str = "dev") -> InstanceDef:
    outcome = parse_instance(name, data)
    assert outcome.ok, [p.message for p in outcome.problems]
    return outcome.value


def messages(data: object, name: str = "dev") -> list[str]:
    outcome = parse_instance(name, data)
    assert not outcome.ok and all(p.code is ErrorCode.INVALID_SETTINGS for p in outcome.problems)
    return [p.message for p in outcome.problems]


def api(url: str = "https://erp.example.com", **extra) -> dict:
    return {"name": "api", "kind": "json2", "url": url, **extra}


SHELL = {"name": "shell", "kind": "docker_exec", "compose_file": "docker-compose.yml", "service": "odoo"}


# ---------------------------------------------------------------- one instance, several routes
def test_an_instance_without_routes_is_valid():
    """Created in the TUI before a route is added: it exists, it cannot run anything yet."""
    assert ok({"label": "new"}).routes == ()


def test_routes_keep_the_users_order_and_their_own_credentials():
    instance = ok({"database": "acme_dev", "routes": [api("http://localhost:8069"), SHELL]})
    assert [r.name for r in instance.routes] == ["api", "shell"]
    assert instance.route("api").credential == CredentialRef(CredentialProvider.SESSION)
    assert instance.route("shell").credential == CredentialRef(CredentialProvider.SYSTEM)
    assert instance.route("shell").odoo_bin == "odoo"
    assert instance.route("shell").endpoint == "compose:docker-compose.yml#odoo"


def test_every_route_kind_has_its_own_settings():
    instance = ok({"database": "db", "routes": [
        api(), {"name": "rpc", "kind": "legacy_rpc", "url": "https://erp.example.com",
                "credential": {"account": "admin"}},
        {"name": "local", "kind": "odoo_shell", "odoo_bin": "src/odoo/odoo-bin", "config": "odoo.conf"},
        {"name": "box", "kind": "docker_exec", "container": "acme-odoo-1"},
        {"name": "ssh", "kind": "ssh", "host": "staging.example.com", "user": "odoo", "port": 2222,
         "odoo_bin": "/opt/odoo/odoo-bin"}]})
    assert [r.endpoint for r in instance.routes] == [
        "https://erp.example.com", "https://erp.example.com", "local:src/odoo/odoo-bin", "container:acme-odoo-1",
        "ssh://odoo@staging.example.com:2222"]


def test_a_shell_route_needs_the_instances_database():
    [message] = messages({"routes": [SHELL]})
    assert "set the instance's database" in message


def test_settings_of_another_kind_are_refused():
    found = " | ".join(messages({"database": "db", "routes": [api(host="x"), {**SHELL, "url": "http://x"}]}))
    assert "unknown settings for a json2 route: host" in found
    assert "unknown settings for a docker_exec route: url" in found


def test_a_database_route_is_refused_until_a_policy_exists():
    [message] = messages({"database": "db", "routes": [{"name": "pg", "kind": "postgres"}]})
    assert "database access policy" in message


def test_route_names_are_unique_and_docker_names_one_target():
    found = " | ".join(messages({"database": "db", "routes": [
        api(), api(), {"name": "box", "kind": "docker_exec", "container": "c", "service": "odoo"}]}))
    assert "two routes are named api" in found and "compose_file and service, or a container" in found


# ---------------------------------------------------------------- transport trust
@pytest.mark.parametrize("url", ["http://localhost:8069", "http://127.0.0.1:8069", "http://[::1]:8069",
                                 "http://odoo.localhost:8069"])
def test_plain_http_is_accepted_for_loopback(url):
    assert ok({"routes": [api(url)]}).routes[0].url.startswith("http://")


@pytest.mark.parametrize("url", ["http://odoo:8069", "http://192.168.1.20:8069", "http://10.0.0.5",
                                 "http://staging.example.com"])
def test_a_private_address_or_a_one_word_host_is_not_trusted_by_itself(url):
    [message] = messages({"routes": [api(url)]})
    assert "insecure_http" in message and "unencrypted" in message
    assert ok({"routes": [api(url, insecure_http=True)]}).routes[0].insecure_http


@pytest.mark.parametrize("url, words", [
    ("ftp://erp.example.com", "https://host"),
    ("https://admin:pw@erp.example.com", "user name or a password"),
    ("https://erp.example.com/?db=x", "query or a fragment"),
    ("https://erp.example.com:99999", "not valid"),
])
def test_invalid_urls(url, words):
    [message] = messages({"routes": [api(url)]})
    assert words in message and "pw" not in message


def test_urls_are_normalised_and_the_origin_kept():
    route = ok({"routes": [api("https://ERP.example.com:443/odoo/")]}).routes[0]
    assert route.url == "https://erp.example.com/odoo" and route.origin == "https://erp.example.com"


# ---------------------------------------------------------------- secrets
@pytest.mark.parametrize("where", ["top", "route", "credential"])
@pytest.mark.parametrize("key", ["api_key", "password", "token", "secret", "API_KEY", "passphrase"])
def test_a_secret_anywhere_is_refused_and_not_echoed(where, key):
    route = api()
    data: dict = {"routes": [route]}
    if where == "top":
        data[key] = "s3cr3t-value"
    elif where == "route":
        route[key] = "s3cr3t-value"
    else:
        route["credential"] = {"provider": "os_store", key: "s3cr3t-value"}
    outcome = parse_instance("prod", data)
    assert not outcome.ok and "s3cr3t-value" not in repr(outcome)
    assert any("secrets never go in settings" in p.message for p in outcome.problems)


# ---------------------------------------------------------------- credential providers
def test_providers_depend_on_the_route_kind():
    found = " | ".join(messages({"database": "db", "routes": [
        {**SHELL, "credential": {"provider": "os_store"}}, api(credential={"provider": "system"})]}))
    assert "docker_exec route takes its credential from: system" in found
    assert "json2 route takes its credential from: env, os_store, session, vault" in found


def test_env_is_opt_in_and_names_its_variable():
    [message] = messages({"routes": [api(credential={"provider": "env"})]})
    assert "there is no default name" in message
    route = ok({"routes": [api(credential={"provider": "env", "variable": "ACME_CI_KEY"})]}).routes[0]
    assert route.credential.variable == "ACME_CI_KEY"


def test_the_legacy_rpc_needs_an_account():
    [message] = messages({"routes": [{"name": "rpc", "kind": "legacy_rpc", "url": "https://erp.example.com"}]})
    assert "set account" in message


def plan(credential: dict | None = None, *, interactive: bool = True, env_override: str | None = None,
         url: str = "https://erp.example.com"):
    instance = ok({"database": "acme", "routes": [api(url, **({"credential": credential} if credential else {}))]})
    return credential_plan(instance, instance.routes[0], interactive=interactive, env_override=env_override)


def test_one_provider_and_no_fallback():
    stored = plan({"provider": "os_store", "account": "admin"}).value
    assert stored.provider is CredentialProvider.OS_STORE and stored.variable is None
    assert stored.slot == "turbodoo/json2/https://erp.example.com/acme/admin"


def test_session_credentials_are_never_asked_for_in_automation():
    assert plan().value.provider is CredentialProvider.SESSION
    outcome = plan(interactive=False)
    assert outcome.problems[0].code is ErrorCode.CREDENTIAL_UNAVAILABLE
    assert (outcome.problems[0].instance, outcome.problems[0].route) == ("dev", "api")


def test_an_automation_run_names_its_variable_on_the_command():
    chosen = plan({"provider": "os_store"}, interactive=False, env_override="ACME_CI_KEY").value
    assert chosen.provider is CredentialProvider.ENV and chosen.variable == "ACME_CI_KEY"


def test_a_shell_route_takes_no_variable():
    instance = ok({"database": "db", "routes": [SHELL]})
    outcome = credential_plan(instance, instance.routes[0], interactive=False, env_override="X")
    assert outcome.problems[0].code is ErrorCode.CREDENTIAL_UNAVAILABLE
    assert credential_plan(instance, instance.routes[0], interactive=False).value.provider is CredentialProvider.SYSTEM


def test_a_secret_slot_is_never_shared_across_endpoints_databases_or_accounts():
    base = ok({"database": "acme", "routes": [api(credential={"provider": "os_store", "account": "admin"})]})
    other_host = ok({"database": "acme", "routes": [api("https://evil.example.net",
                                                        credential={"provider": "os_store", "account": "admin"})]})
    other_db = ok({"database": "acme_test", "routes": [api(credential={"provider": "os_store", "account": "admin"})]})
    other_account = ok({"database": "acme", "routes": [api(credential={"provider": "os_store", "account": "bot"})]})
    slots = {secret_slot(i.routes[0], i.database) for i in (base, other_host, other_db, other_account)}
    assert len(slots) == 4


def test_writes_is_an_explicit_true_on_json2_routes_only():
    from turbodoo.core.instances import dump_route
    api = {"name": "api", "kind": "json2", "url": "https://erp.example.com"}
    route = ok({"routes": [{**api, "writes": True}]}).routes[0]
    assert route.writes and dump_route(route)["writes"] is True
    plain = ok({"routes": [api]}).routes[0]
    assert not plain.writes and "writes" not in dump_route(plain)
    assert any("writes is true or false" in m for m in messages({"routes": [{**api, "writes": "yes"}]}))
    shell = {"name": "sh", "kind": "odoo_shell", "odoo_bin": "odoo-bin", "writes": True}
    assert any("unknown settings for a odoo_shell route: writes" in m for m in messages({"routes": [shell]}))
