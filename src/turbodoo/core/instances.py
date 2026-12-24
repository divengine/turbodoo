# SPDX-License-Identifier: GPL-3.0-or-later
"""Logical Odoo instances and their access routes, as written in settings, without ever holding a secret.

An **instance** is one Odoo deployment and one database: what the user thinks
of as "staging" or "the docker dev server". A **route** is one way to reach
it: the JSON-2 API, the legacy RPC, an ``odoo-bin shell`` on this machine, a
``docker compose exec``, an ``ssh`` session. One instance may have several
routes. Each route has its own credential, its own capabilities and its own
identity on the server; nothing is inherited from another route
(docs/architecture/targets-and-capabilities.md, 4 and 5).

Every function here is pure: settings arrive as mappings (and leave as mappings:
``dump_instance``), nothing is read from disk, nothing is executed, and no
secret is ever looked up.
"""

from __future__ import annotations

import enum
import ipaddress
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from turbodoo.core.problems import ErrorCode, Outcome, Problem

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
NAME_RULE = "1-64 lowercase letters, digits, '-' or '_', starting with a letter or digit"
SECRET_KEYS = frozenset({"api_key", "apikey", "key", "password", "passwd", "passphrase", "secret", "token",
                         "bearer", "private_key", "identity_file"})
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
SSH_WORD = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._:\[\]-]*")


class RouteKind(enum.Enum):
    JSON2 = "json2"              # POST /json/2/<model>/<method>, from Odoo 19
    LEGACY_RPC = "legacy_rpc"    # /xmlrpc/2 or /jsonrpc: deprecated, the planned route for 18
    ODOO_SHELL = "odoo_shell"    # odoo-bin shell on this machine
    DOCKER_EXEC = "docker_exec"  # odoo shell inside a container (docker compose exec, docker exec)
    SSH = "ssh"                  # odoo-bin shell on another machine, over ssh
    POSTGRES = "postgres"        # direct database access: refused until a separate policy is accepted


HTTP_ROUTES = frozenset({RouteKind.JSON2, RouteKind.LEGACY_RPC})
SHELL_ROUTES = frozenset({RouteKind.ODOO_SHELL, RouteKind.DOCKER_EXEC, RouteKind.SSH})
# A route that starts a program on this machine runs what the settings name: it needs a trusted workspace.
EXECUTING_ROUTES = SHELL_ROUTES


class CredentialProvider(enum.Enum):
    """Where a route's secret comes from. The user picks one per route; there is no fallback chain."""

    SESSION = "session"    # asked in the interface, kept in memory for this session only
    OS_STORE = "os_store"  # the OS secure store (keyring extra), under this route's own slot
    VAULT = "vault"        # a portable encrypted vault with a passphrase of the user's (future, #11)
    ENV = "env"            # an environment variable named explicitly: opt-in, for automation
    SYSTEM = "system"      # the tool authenticates itself (ssh-agent, docker permissions); Turbodoo holds nothing


PROVIDERS = {
    RouteKind.JSON2: frozenset({CredentialProvider.SESSION, CredentialProvider.OS_STORE, CredentialProvider.VAULT,
                                CredentialProvider.ENV}),
    RouteKind.LEGACY_RPC: frozenset({CredentialProvider.SESSION, CredentialProvider.OS_STORE,
                                     CredentialProvider.VAULT, CredentialProvider.ENV}),
    RouteKind.ODOO_SHELL: frozenset({CredentialProvider.SYSTEM}),
    RouteKind.DOCKER_EXEC: frozenset({CredentialProvider.SYSTEM}),
    RouteKind.SSH: frozenset({CredentialProvider.SYSTEM}),
}
DEFAULT_PROVIDER = {kind: (CredentialProvider.SYSTEM if kind in SHELL_ROUTES else CredentialProvider.SESSION)
                    for kind in PROVIDERS}


@dataclass(frozen=True)
class CredentialRef:
    """Which provider gives the route's secret, and which account it is for. Never the secret itself."""

    provider: CredentialProvider
    account: str | None = None   # a non-secret label: the Odoo login, or a name such as "readonly-bot"
    variable: str | None = None  # the environment variable, only with provider ENV


@dataclass(frozen=True)
class RouteDef:
    """One configured way to reach an instance. Which fields apply depends on ``kind`` (``ROUTE_KEYS``)."""

    name: str
    kind: RouteKind
    credential: CredentialRef
    url: str | None = None            # HTTP routes: normalised, no user, query or fragment
    insecure_http: bool = False       # HTTP routes: plain http:// to a host that is not loopback, acknowledged
    odoo_bin: str | None = None       # shell routes: the program (a workspace path for odoo_shell)
    python: str | None = None         # odoo_shell: the interpreter that runs odoo_bin (else odoo_bin runs itself)
    config: str | None = None         # shell routes: the Odoo configuration file
    compose_file: str | None = None   # docker_exec: a workspace path, with service
    service: str | None = None        # docker_exec: the compose service
    container: str | None = None      # docker_exec: a container name, instead of compose_file and service
    host: str | None = None           # ssh
    user: str | None = None           # ssh: the login on the host (not a secret)
    port: int | None = None           # ssh
    interactive: bool = False         # shell routes: Instances > Odoo shell may open an Odoo shell on a terminal
    writes: bool = False              # json2: OQL may change records, each change confirmed (oql.md, 6.1)

    @property
    def origin(self) -> str | None:
        """Scheme, host and port of an HTTP route: its secret is only ever sent there, never across a redirect."""
        if self.url is None:
            return None
        parts = urlsplit(self.url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def endpoint(self) -> str:
        """Where the route goes, for people and for the secret slot. Never contains a secret."""
        if self.kind in HTTP_ROUTES:
            return self.url or ""
        if self.kind is RouteKind.DOCKER_EXEC:
            return f"container:{self.container}" if self.container else f"compose:{self.compose_file}#{self.service}"
        if self.kind is RouteKind.SSH:
            who = f"{self.user}@" if self.user else ""
            return f"ssh://{who}{self.host}" + (f":{self.port}" if self.port else "")
        return f"local:{self.odoo_bin}"


@dataclass(frozen=True)
class InstanceDef:
    """A logical Odoo instance: one deployment and one database, reached through zero or more routes."""

    name: str
    database: str | None = None        # the one database every route works on; shell routes need it
    label: str | None = None
    sources: tuple[str, ...] = ()      # names of the workspace's source roots this instance runs (optional)
    routes: tuple[RouteDef, ...] = ()  # in the user's order: the first route that accepts an operation runs it

    def route(self, name: str) -> RouteDef | None:
        return next((r for r in self.routes if r.name == name), None)


# ------------------------------------------------------------------ validation
COMMON_ROUTE_KEYS = frozenset({"name", "kind", "credential"})
ROUTE_KEYS = {
    RouteKind.JSON2: frozenset({"url", "insecure_http", "writes"}),
    RouteKind.LEGACY_RPC: frozenset({"url", "insecure_http"}),
    RouteKind.ODOO_SHELL: frozenset({"python", "odoo_bin", "config", "interactive"}),
    RouteKind.DOCKER_EXEC: frozenset({"compose_file", "service", "container", "odoo_bin", "config", "interactive"}),
    RouteKind.SSH: frozenset({"host", "user", "port", "odoo_bin", "config", "interactive"}),
}
INSTANCE_KEYS = frozenset({"label", "database", "sources", "routes"})
CREDENTIAL_KEYS = frozenset({"provider", "account", "variable"})


def secret_keys(data: object, where: str) -> list[str]:
    """Every key that names a secret, at any depth. The values are never read."""
    found: list[str] = []
    if isinstance(data, Mapping):
        for key, value in data.items():
            path = f"{where}.{key}" if where else str(key)
            if str(key).lower() in SECRET_KEYS:
                found.append(path)
            else:
                found += secret_keys(value, path)
    elif isinstance(data, Sequence) and not isinstance(data, str):
        for index, value in enumerate(data):
            found += secret_keys(value, f"{where}[{index}]")
    return found


def is_loopback(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalise_url(raw: str, *, insecure_http: bool) -> tuple[str | None, str | None]:
    """``(url, None)`` normalised, or ``(None, why)``. A private address or a one-word host is not loopback:
    being on a private network does not make plain HTTP safe, so it needs ``insecure_http``."""
    try:
        parts = urlsplit(raw.strip())
        port = parts.port  # raises on an invalid port
    except ValueError:
        return None, "the URL is not valid"
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        return None, "the URL must be https://host (or http:// for a loopback host)"
    if parts.username is not None or parts.password is not None:
        return None, "the URL must not contain a user name or a password"
    if parts.query or parts.fragment:
        return None, "the URL must not contain a query or a fragment"
    if scheme == "http" and not (insecure_http or is_loopback(host)):
        return None, ("plain http:// sends the credential unencrypted: it is accepted for a loopback host "
                      "(or a tunnel to one), or with insecure_http set on this route to accept the risk")
    default_port = {"https": 443, "http": 80}[scheme]
    shown_host = f"[{host}]" if ":" in host else host
    netloc = shown_host if port in (None, default_port) else f"{shown_host}:{port}"
    return urlunsplit((scheme, netloc, parts.path.rstrip("/"), "", "")), None


class _Collector:
    def __init__(self, instance: str) -> None:
        self.instance = instance
        self.problems: list[Problem] = []

    def bad(self, setting: str, message: str, route: str | None = None) -> None:
        self.problems.append(Problem(ErrorCode.INVALID_SETTINGS, message, instance=self.instance, route=route,
                                     setting=setting))


def _text(data: Mapping, key: str, where: str, out: _Collector, route: str | None = None) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        out.bad(f"{where}.{key}", f"{key} is a non-empty text, or left out", route)
        return None
    return value.strip()


def _credential(data: object, kind: RouteKind, where: str, out: _Collector, route: str) -> CredentialRef:
    default = CredentialRef(DEFAULT_PROVIDER[kind])
    if data is None:
        return default
    if not isinstance(data, Mapping):
        out.bad(where, 'credential is a mapping, for example {"provider": "os_store", "account": "admin"}', route)
        return default
    unknown = sorted(str(k) for k in data if k not in CREDENTIAL_KEYS and str(k).lower() not in SECRET_KEYS)
    if unknown:
        out.bad(where, f"unknown credential settings: {', '.join(unknown)}", route)
    try:
        provider = CredentialProvider(data.get("provider", DEFAULT_PROVIDER[kind].value))
    except ValueError:
        out.bad(f"{where}.provider", f"provider is one of: {', '.join(p.value for p in CredentialProvider)}", route)
        return default
    if provider not in PROVIDERS[kind]:
        allowed = ", ".join(sorted(p.value for p in PROVIDERS[kind]))
        out.bad(f"{where}.provider", f"a {kind.value} route takes its credential from: {allowed}", route)
    account = _text(data, "account", where, out, route)
    variable = data.get("variable")
    if provider is CredentialProvider.ENV:
        if not isinstance(variable, str) or not ENV_NAME.fullmatch(variable):
            out.bad(f"{where}.variable", "provider env needs variable: the name of an environment variable "
                    "(A-Z, 0-9, _); there is no default name", route)
            variable = None
    elif variable is not None:
        out.bad(f"{where}.variable", "variable applies only to provider env", route)
        variable = None
    return CredentialRef(provider, account, variable)


def _route(data: object, index: int, database: str | None, out: _Collector) -> RouteDef | None:
    where = f"instances.{out.instance}.routes[{index}]"
    if not isinstance(data, Mapping):
        out.bad(where, "a route is a mapping with a name and a kind")
        return None
    name = data.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        out.bad(f"{where}.name", f"a route name is {NAME_RULE}")
        name = f"#{index}"
    try:
        kind = RouteKind(data.get("kind"))
    except ValueError:
        out.bad(f"{where}.kind", f"kind is one of: {', '.join(k.value for k in RouteKind if k in ROUTE_KEYS)}", name)
        return None
    if kind is RouteKind.POSTGRES:
        out.bad(f"{where}.kind", "direct database routes need an accepted database access policy first", name)
        return None
    unknown = sorted(str(k) for k in data
                     if k not in COMMON_ROUTE_KEYS | ROUTE_KEYS[kind] and str(k).lower() not in SECRET_KEYS)
    if unknown:
        out.bad(where, f"unknown settings for a {kind.value} route: {', '.join(unknown)}", name)
    credential = _credential(data.get("credential"), kind, f"{where}.credential", out, name)
    if kind is RouteKind.LEGACY_RPC and credential.account is None:
        out.bad(f"{where}.credential.account", "the legacy RPC authenticates a login: set account", name)
    fields: dict[str, object] = {}

    if kind in HTTP_ROUTES:
        insecure = data.get("insecure_http", False)
        if not isinstance(insecure, bool):
            out.bad(f"{where}.insecure_http", "insecure_http is true or false", name)
            insecure = False
        url = data.get("url")
        if not isinstance(url, str) or not url.strip():
            out.bad(f"{where}.url", f"a {kind.value} route needs a url", name)
        else:
            normalised, message = normalise_url(url, insecure_http=insecure)
            if message:
                out.bad(f"{where}.url", message, name)
            fields.update(url=normalised, insecure_http=insecure)
        if kind is RouteKind.JSON2:
            writes = data.get("writes", False)
            if not isinstance(writes, bool):  # changes to records: only an explicit true allows them
                out.bad(f"{where}.writes", "writes is true or false", name)
                writes = False
            fields["writes"] = writes
    else:
        if database is None:
            out.bad(where, f"a {kind.value} route opens one database: set the instance's database", name)
        for key in ("python", "odoo_bin", "config", "compose_file", "service", "container", "host", "user"):
            if key in ROUTE_KEYS[kind]:
                fields[key] = _text(data, key, where, out, name)
        if kind is RouteKind.ODOO_SHELL and not fields["odoo_bin"]:
            out.bad(f"{where}.odoo_bin", "an odoo_shell route needs odoo_bin: the odoo-bin to run", name)
        if kind is RouteKind.DOCKER_EXEC:
            fields["odoo_bin"] = fields["odoo_bin"] or "odoo"
            compose = bool(fields["compose_file"] and fields["service"])
            if compose == bool(fields["container"]) or (fields["compose_file"] is None) != (fields["service"] is None):
                out.bad(where, "a docker_exec route names compose_file and service, or a container", name)
        if kind is RouteKind.SSH:
            if not fields["host"]:
                out.bad(f"{where}.host", "an ssh route needs a host", name)
            for key in ("host", "user"):  # never an option of ssh's: "-oProxyCommand=..." would run a program
                if fields[key] and not SSH_WORD.fullmatch(fields[key]):
                    out.bad(f"{where}.{key}", f"an ssh {key} is a name or an address (letters, digits, '.', '-', "
                            "'_', ':'), not starting with '-'", name)
            if not fields["odoo_bin"]:
                out.bad(f"{where}.odoo_bin", "an ssh route needs odoo_bin: the odoo-bin on that host", name)
            port = data.get("port")
            if port is not None and (not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536):
                out.bad(f"{where}.port", "port is a number from 1 to 65535", name)
                port = None
            fields["port"] = port
        interactive = data.get("interactive", False)
        if not isinstance(interactive, bool):  # an interactive shell can write: only an explicit true allows it
            out.bad(f"{where}.interactive", "interactive is true or false", name)
            interactive = False
        fields["interactive"] = interactive
    return RouteDef(name=name, kind=kind, credential=credential, **fields)


def parse_instance(name: str, data: object) -> Outcome[InstanceDef]:
    """An instance from its settings entry. Every problem is reported at once; no secret is kept or echoed."""
    out = _Collector(name)
    if not NAME.fullmatch(name):
        out.bad(f"instances.{name}", f"an instance name is {NAME_RULE}")
    if not isinstance(data, Mapping):
        out.bad(f"instances.{name}", "an instance is a mapping of settings")
        return Outcome.failure(*out.problems)
    secrets = secret_keys(data, f"instances.{name}")
    if secrets:
        out.bad(f"instances.{name}", f"secrets never go in settings ({', '.join(secrets)}): choose a credential "
                "provider for the route instead")
    unknown = sorted(str(k) for k in data if k not in INSTANCE_KEYS and str(k).lower() not in SECRET_KEYS)
    if unknown:
        out.bad(f"instances.{name}", f"unknown settings: {', '.join(unknown)}")
    database = _text(data, "database", f"instances.{name}", out)
    label = _text(data, "label", f"instances.{name}", out)
    sources = data.get("sources", [])
    if not (isinstance(sources, list) and all(isinstance(s, str) and NAME.fullmatch(s) for s in sources)):
        out.bad(f"instances.{name}.sources", "sources is a list of source root names")
        sources = []
    raw_routes = data.get("routes", [])
    routes: list[RouteDef] = []
    if not isinstance(raw_routes, list):
        out.bad(f"instances.{name}.routes", "routes is a list, in the order the routes are preferred")
        raw_routes = []
    for index, raw in enumerate(raw_routes):
        route = _route(raw, index, database, out)
        if route is not None:
            if any(r.name == route.name for r in routes):
                out.bad(f"instances.{name}.routes[{index}].name", f"two routes are named {route.name}", route.name)
            routes.append(route)
    if out.problems:
        return Outcome.failure(*out.problems)
    return Outcome.success(InstanceDef(name, database, label, tuple(sources), tuple(routes)))


_ROUTE_ORDER = ("host", "user", "port", "container", "compose_file", "service", "python", "odoo_bin", "config",
                "interactive")


def dump_route(route: RouteDef) -> dict[str, object]:
    """A route's settings entry: ``parse_instance`` reads it back as the same route. Defaults are left out."""
    data: dict[str, object] = {"name": route.name, "kind": route.kind.value}
    if route.kind in HTTP_ROUTES:
        data["url"] = route.url
        if route.insecure_http:
            data["insecure_http"] = True
        if route.writes:
            data["writes"] = True
    else:
        for key in sorted(ROUTE_KEYS[route.kind], key=_ROUTE_ORDER.index):
            value = getattr(route, key)
            if value is None or value is False or (route.kind is RouteKind.DOCKER_EXEC and key == "odoo_bin"
                                                   and value == "odoo"):
                continue
            data[key] = value
    ref = route.credential
    if ref != CredentialRef(DEFAULT_PROVIDER[route.kind]):
        credential: dict[str, object] = {"provider": ref.provider.value}
        if ref.account is not None:
            credential["account"] = ref.account
        if ref.variable is not None:
            credential["variable"] = ref.variable
        data["credential"] = credential
    return data


def dump_instance(instance: InstanceDef) -> dict[str, object]:
    """An instance's settings entry, without its name (the key it is stored under). Never a secret."""
    data: dict[str, object] = {}
    if instance.label is not None:
        data["label"] = instance.label
    if instance.database is not None:
        data["database"] = instance.database
    if instance.sources:
        data["sources"] = list(instance.sources)
    if instance.routes:
        data["routes"] = [dump_route(r) for r in instance.routes]
    return data


# ------------------------------------------------------------------ credentials
@dataclass(frozen=True)
class CredentialPlan:
    """What the adapter will do to get the secret: one provider, one slot. Never the secret."""

    provider: CredentialProvider
    slot: str | None = None      # the OS store or vault entry; unique to the route, endpoint, database and account
    variable: str | None = None  # provider ENV only


def secret_slot(route: RouteDef, database: str | None) -> str:
    """The key a secret is stored under. Another endpoint, database or account never finds it.

    A workspace copied from someone else therefore cannot make Turbodoo send
    a stored secret to a host it names: that host has its own, empty, slot.
    """
    return "/".join(("turbodoo", route.kind.value, route.endpoint, database or "-", route.credential.account or "-"))


def credential_plan(instance: InstanceDef, route: RouteDef, *, interactive: bool,
                    env_override: str | None = None) -> Outcome[CredentialPlan]:
    """The one provider to use for ``route``. No fallback: a provider that cannot give the secret is a problem.

    ``env_override`` is the per-command choice of an automation run
    (``--credential-env VAR``): it replaces the configured provider of an HTTP
    route for that command only. Nothing reads an environment variable that
    neither the settings nor the command named.
    """
    def unavailable(message: str) -> Outcome[CredentialPlan]:
        return Outcome.failure(Problem(ErrorCode.CREDENTIAL_UNAVAILABLE, message, instance=instance.name,
                                       route=route.name))

    ref = route.credential
    if env_override is not None:
        if route.kind not in HTTP_ROUTES:
            return unavailable(f"a {route.kind.value} route authenticates through the system tool, not a variable")
        if not ENV_NAME.fullmatch(env_override):
            return unavailable("the variable is named with A-Z, 0-9 and _")
        return Outcome.success(CredentialPlan(CredentialProvider.ENV, variable=env_override))
    if ref.provider is CredentialProvider.SYSTEM:
        return Outcome.success(CredentialPlan(CredentialProvider.SYSTEM))
    if ref.provider is CredentialProvider.ENV:
        return Outcome.success(CredentialPlan(CredentialProvider.ENV, variable=ref.variable))
    if ref.provider is CredentialProvider.SESSION and not interactive:
        return unavailable("this route asks for its credential in an interactive session; an automation run "
                           "names a variable explicitly (provider env, or --credential-env)")
    if ref.provider is CredentialProvider.SESSION:
        return Outcome.success(CredentialPlan(CredentialProvider.SESSION))
    return Outcome.success(CredentialPlan(ref.provider, slot=secret_slot(route, instance.database)))
