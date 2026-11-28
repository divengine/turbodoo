# SPDX-License-Identifier: GPL-3.0-or-later
"""Connection profiles: validation, normalised URLs, credential references, and no secret ever kept."""

from __future__ import annotations

import pytest

from turbodoo.core.problems import ErrorCode
from turbodoo.core.profiles import (
    ConnectionProfile,
    CredentialRef,
    CredentialSource,
    Protocol,
    credential_sources,
    default_env_name,
    parse_profile,
)


def ok(name: str, data: dict) -> ConnectionProfile:
    outcome = parse_profile(name, data)
    assert outcome.ok, [p.message for p in outcome.problems]
    return outcome.value


def messages(name: str, data: object) -> list[str]:
    outcome = parse_profile(name, data)
    assert not outcome.ok
    assert all(p.code is ErrorCode.INVALID_PROFILE for p in outcome.problems)
    return [p.message for p in outcome.problems]


def test_a_minimal_profile():
    profile = ok("staging", {"url": "https://Staging.Example.com/"})
    assert profile == ConnectionProfile(name="staging", url="https://staging.example.com",
                                        credential=CredentialRef(env="TURBODOO_STAGING_API_KEY"))
    assert profile.protocol is Protocol.AUTO and profile.database is None and not profile.credential.keyring


def test_database_protocol_and_credential_reference():
    profile = ok("odoo-20-lab", {"url": "https://odoo.example.com:8443/odoo/", "database": "lab_20",
                                 "protocol": "json2", "credential": {"env": "LAB_KEY", "keyring": True}})
    assert profile.url == "https://odoo.example.com:8443/odoo"
    assert profile.origin == "https://odoo.example.com:8443"
    assert profile.database == "lab_20" and profile.protocol is Protocol.JSON2
    assert profile.credential == CredentialRef(env="LAB_KEY", keyring=True)


def test_default_ports_are_dropped():
    assert ok("a", {"url": "https://h.example.com:443"}).url == "https://h.example.com"


@pytest.mark.parametrize("url", ["http://localhost:8069", "http://127.0.0.1:8069", "http://[::1]:8069",
                                 "http://odoo.localhost:8069"])
def test_plain_http_is_accepted_for_loopback(url):
    assert ok("local", {"url": url}).url.startswith("http://")


def test_plain_http_elsewhere_needs_an_explicit_choice():
    """A docker-compose host such as http://odoo:8069 is common in development: allowed, but only when asked."""
    [message] = messages("dev", {"url": "http://odoo:8069"})
    assert "allow_http" in message
    assert ok("dev", {"url": "http://odoo:8069", "allow_http": True}).url == "http://odoo:8069"


@pytest.mark.parametrize("key", ["api_key", "password", "token", "secret", "API_KEY", "key"])
def test_a_secret_in_a_profile_is_refused_and_not_echoed(key):
    outcome = parse_profile("prod", {"url": "https://erp.example.com", key: "s3cr3t-value"})
    assert not outcome.ok and outcome.value is None
    text = repr(outcome)
    assert "s3cr3t-value" not in text
    assert any("secrets never go in a profile" in p.message for p in outcome.problems)


def test_a_secret_inside_credential_is_refused():
    outcome = parse_profile("prod", {"url": "https://erp.example.com", "credential": {"password": "hunter2"}})
    assert not outcome.ok and "hunter2" not in repr(outcome)


@pytest.mark.parametrize("url, words", [
    ("ftp://erp.example.com", "https://host"),
    ("https://admin:pw@erp.example.com", "user name or a password"),
    ("https://erp.example.com/?db=x", "query or a fragment"),
    ("https://erp.example.com:99999", "not valid"),
    ("erp.example.com", "https://host"),
])
def test_invalid_urls(url, words):
    [message] = messages("x", {"url": url})
    assert words in message
    assert "pw" not in message


def test_every_problem_is_reported_at_once():
    found = messages("Bad Name", {"url": "", "protocol": "soap", "databse": "typo", "credential": {"env": "lower"}})
    joined = " | ".join(found)
    for words in ("profile name", "needs a url", "protocol is one of", "unknown settings: databse",
                  "credential.env"):
        assert words in joined


def test_not_a_mapping():
    assert messages("x", ["https://erp.example.com"])


def test_default_environment_variable_is_per_profile():
    assert default_env_name("odoo-20_lab") == "TURBODOO_ODOO_20_LAB_API_KEY"


def test_credential_order_environment_selected_keyring_then_prompt():
    plain, with_keyring = CredentialRef(env="K"), CredentialRef(env="K", keyring=True)
    assert credential_sources(plain, interactive=True) == (CredentialSource.ENVIRONMENT, CredentialSource.PROMPT)
    assert credential_sources(with_keyring, interactive=True) == (
        CredentialSource.ENVIRONMENT, CredentialSource.KEYRING, CredentialSource.PROMPT)


def test_never_a_prompt_when_not_interactive():
    assert CredentialSource.PROMPT not in credential_sources(CredentialRef(env="K", keyring=True), interactive=False)
