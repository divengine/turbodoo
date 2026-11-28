# SPDX-License-Identifier: GPL-3.0-or-later
"""Connection profiles: how to reach an Odoo instance, by name, without ever holding its secret.

A profile is read from the user's settings as a plain mapping and validated
here. It holds the URL, an optional database, the protocol choice and a
*reference* to where the API key comes from. A key, password or token in a
profile is refused, not stored (docs/architecture/targets-and-capabilities.md, 4).
"""

from __future__ import annotations

import enum
import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from turbodoo.core.problems import ErrorCode, Outcome, Problem

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
SECRET_KEYS = frozenset({"api_key", "apikey", "key", "password", "passwd", "secret", "token", "bearer"})
KNOWN_KEYS = frozenset({"url", "database", "protocol", "credential", "allow_http"})
CREDENTIAL_KEYS = frozenset({"env", "keyring"})
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")


class Protocol(enum.Enum):
    AUTO = "auto"              # JSON-2 for 19 and 20; for 18, the legacy RPC once its adapter exists
    JSON2 = "json2"            # /json/2/<model>/<method>, from Odoo 19
    LEGACY_RPC = "legacy_rpc"  # /xmlrpc/2 or /jsonrpc: planned for 18, no adapter yet


class CredentialSource(enum.Enum):
    ENVIRONMENT = "environment"
    KEYRING = "keyring"
    PROMPT = "prompt"


@dataclass(frozen=True)
class CredentialRef:
    """Where the key of a profile may come from. Never the key itself."""

    env: str              # the environment variable that may hold it
    keyring: bool = False  # the OS keyring, only when the profile selects it explicitly


@dataclass(frozen=True)
class ConnectionProfile:
    name: str
    url: str                     # normalised: scheme://host[:port][/path], no user, query or fragment
    database: str | None = None  # sent as X-Odoo-Database only when set
    protocol: Protocol = Protocol.AUTO
    credential: CredentialRef = CredentialRef(env="")
    allow_http: bool = False     # plain HTTP to a host that is not loopback, by explicit choice

    @property
    def origin(self) -> str:
        """Scheme, host and port: a key is only ever sent to this origin (never across a redirect)."""
        parts = urlsplit(self.url)
        return f"{parts.scheme}://{parts.netloc}"


def default_env_name(profile_name: str) -> str:
    """``TURBODOO_<NAME>_API_KEY``: one variable per profile, so a key is never sent to another host."""
    return "TURBODOO_" + re.sub(r"[^A-Z0-9]", "_", profile_name.upper()) + "_API_KEY"


def credential_sources(ref: CredentialRef, *, interactive: bool) -> tuple[CredentialSource, ...]:
    """The order to try: the environment, the keyring if selected, then a prompt only when interactive."""
    sources = [CredentialSource.ENVIRONMENT]
    if ref.keyring:
        sources.append(CredentialSource.KEYRING)
    if interactive:
        sources.append(CredentialSource.PROMPT)
    return tuple(sources)


def _is_loopback(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalise_url(raw: str, *, allow_http: bool) -> str | Problem:
    try:
        parts = urlsplit(raw.strip())
        port = parts.port  # raises on an invalid port
    except ValueError:
        return Problem(ErrorCode.INVALID_PROFILE, "the URL is not valid")
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("https", "http") or not host:
        return Problem(ErrorCode.INVALID_PROFILE, "the URL must be https://host (or http:// for a local server)")
    if parts.username is not None or parts.password is not None:
        return Problem(ErrorCode.INVALID_PROFILE, "the URL must not contain a user name or a password")
    if parts.query or parts.fragment:
        return Problem(ErrorCode.INVALID_PROFILE, "the URL must not contain a query or a fragment")
    if scheme == "http" and not (allow_http or _is_loopback(host)):
        return Problem(ErrorCode.INVALID_PROFILE,
                       "plain http:// is only accepted for a loopback host, or with allow_http set in the profile")
    default_port = {"https": 443, "http": 80}[scheme]
    shown_host = f"[{host}]" if ":" in host else host
    netloc = shown_host if port in (None, default_port) else f"{shown_host}:{port}"
    return urlunsplit((scheme, netloc, parts.path.rstrip("/"), "", ""))


def parse_profile(name: str, data: Mapping[str, object]) -> Outcome[ConnectionProfile]:
    """A profile from its settings entry; every problem is reported, and nothing secret is kept."""
    problems: list[Problem] = []

    def bad(message: str) -> None:
        problems.append(Problem(ErrorCode.INVALID_PROFILE, message, profile=name))

    if not NAME.fullmatch(name):
        bad("a profile name is 1-64 lowercase letters, digits, '-' or '_', starting with a letter or digit")
    if not isinstance(data, Mapping):
        bad("a profile is a mapping of settings")
        return Outcome.failure(*problems)
    secrets = sorted(k for k in data if str(k).lower() in SECRET_KEYS)
    credential = data.get("credential", {})
    if isinstance(credential, Mapping):
        secrets += sorted(f"credential.{k}" for k in credential if str(k).lower() in SECRET_KEYS)
    if secrets:
        bad(f"secrets never go in a profile ({', '.join(secrets)}): use the environment, the keyring or the prompt")
    unknown = sorted(str(k) for k in data if k not in KNOWN_KEYS and str(k).lower() not in SECRET_KEYS)
    if unknown:
        bad(f"unknown settings: {', '.join(unknown)}")

    allow_http = data.get("allow_http", False)
    if not isinstance(allow_http, bool):
        bad("allow_http is true or false")
        allow_http = False

    url = data.get("url")
    normalised: str | None = None
    if not isinstance(url, str) or not url.strip():
        bad("the profile needs a url")
    else:
        result = normalise_url(url, allow_http=allow_http)
        if isinstance(result, Problem):
            problems.append(Problem(result.code, result.message, profile=name))
        else:
            normalised = result

    database = data.get("database")
    if database is not None and (not isinstance(database, str) or not database.strip()):
        bad("database is the name of a database, or left out")
        database = None

    try:
        protocol = Protocol(data.get("protocol", "auto"))
    except ValueError:
        bad(f"protocol is one of: {', '.join(p.value for p in Protocol)}")
        protocol = Protocol.AUTO

    env, keyring = default_env_name(name), False
    if not isinstance(credential, Mapping):
        bad("credential is a mapping: {\"env\": \"VARIABLE\", \"keyring\": true}")
    else:
        extra = sorted(str(k) for k in credential if k not in CREDENTIAL_KEYS and str(k).lower() not in SECRET_KEYS)
        if extra:
            bad(f"unknown credential settings: {', '.join(extra)}")
        env = credential.get("env", env)
        if not isinstance(env, str) or not ENV_NAME.fullmatch(env):
            bad("credential.env is the name of an environment variable (A-Z, 0-9, _)")
            env = default_env_name(name)
        keyring = credential.get("keyring", False)
        if not isinstance(keyring, bool):
            bad("credential.keyring is true or false")
            keyring = False

    if problems or normalised is None:
        return Outcome.failure(*problems)
    return Outcome.success(ConnectionProfile(
        name=name, url=normalised, database=database.strip() if isinstance(database, str) else None,
        protocol=protocol, credential=CredentialRef(env=env, keyring=keyring), allow_http=allow_http,
    ))
