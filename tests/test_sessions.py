# SPDX-License-Identifier: GPL-3.0-or-later
"""The target and capability contract, played through the scenarios of
docs/architecture/targets-and-capabilities.md, section 9. Everything is synthetic: no network, no Odoo."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from turbodoo.core.capabilities import (
    Capability,
    Evidence,
    EvidenceKind,
    Finding,
    PermissionKey,
    ServerIdentity,
    State,
)
from turbodoo.core.problems import ErrorCode, Problem
from turbodoo.core.profiles import parse_profile
from turbodoo.core.sessions import (
    INSTANCE_INFO,
    LIST_MODELS,
    LIST_MODULES,
    SCAN_ADDONS,
    Decision,
    OperationSpec,
    TargetSession,
    list_fields,
)
from turbodoo.core.targets import OdooTarget, TargetKind
from turbodoo.core.versions import OdooVersion

T0 = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def probed(detail: str, ref: str = "") -> Evidence:
    return Evidence(EvidenceKind.PROBED, detail, ref=ref, observed_at=T0)


def error(ref: str, detail: str = "the server refused") -> Evidence:
    return Evidence(EvidenceKind.ERROR, detail, ref=ref, observed_at=T0)


def instance(name: str = "staging", **extra) -> TargetSession:
    profile = parse_profile(name, {"url": "https://erp.example.com", **extra}).value
    return TargetSession(OdooTarget.instance(profile), profile)


def connected(major: int, *, user_id: int | None = 7, json2: bool = True, **extra) -> TargetSession:
    """A session after the probes of `instance info`: /web/version, then res.users/context_get."""
    session = instance(**extra)
    session.identify(ServerIdentity(OdooVersion(major, 0, f"{major}.0"), user_id), probed("answered", "GET /web/version 200"))
    if json2:
        session.record_capability(Capability.API_JSON2, Finding(State.SUPPORTED, (
            probed("an authenticated call succeeded", "POST /json/2/res.users/context_get 200"),)))
    return session


# ---------------------------------------------------------------- targets and profiles
def test_an_instance_needs_a_profile_and_a_folder_does_not():
    profile = parse_profile("p", {"url": "https://erp.example.com"}).value
    with pytest.raises(ValueError):
        TargetSession(OdooTarget.instance(profile))
    with pytest.raises(ValueError):
        TargetSession(OdooTarget.local("addons"), profile)


def test_target_identity_names_the_database_but_no_credential():
    session = instance(database="lab_20")
    assert session.target == OdooTarget(TargetKind.ODOO_INSTANCE, "https://erp.example.com", "lab_20", "staging")
    assert session.target.describe() == "staging: https://erp.example.com (database lab_20)"
    assert "TURBODOO_STAGING_API_KEY" not in json.dumps(session.report.to_dict())


# ---------------------------------------------------------------- S1: a local addons folder, no server
def test_s1_local_folder_offers_no_server_capabilities():
    session = TargetSession(OdooTarget.local("./addons"))
    report = session.report
    for cap in (Capability.SERVER_VERSION, Capability.API_JSON2, Capability.API_LEGACY_RPC):
        assert report.capability(cap).state is State.UNSUPPORTED
    assert report.capability(Capability.SOURCE_READ).state is State.UNKNOWN  # until the folder is read (#5)
    assert session.require(SCAN_ADDONS).problem.code is ErrorCode.CAPABILITY_UNKNOWN
    session.record_capability(Capability.SOURCE_READ, Finding(State.SUPPORTED, (probed("the folder was listed"),)))
    assert session.require(SCAN_ADDONS).decision is Decision.ALLOW
    gate = session.require(INSTANCE_INFO)
    assert gate.decision is Decision.REFUSE and gate.problem.code is ErrorCode.UNSUPPORTED


# ---------------------------------------------------------------- S2: Odoo 20, read-only key, limited user
def test_s2_nothing_runs_before_the_instance_is_identified():
    session = instance()
    assert session.require(INSTANCE_INFO).decision is Decision.ALLOW  # the operation that identifies it
    gate = session.require(LIST_MODELS)
    assert gate.problem.code is ErrorCode.CAPABILITY_UNKNOWN and "connect first" in gate.problem.message


def test_s2_documented_json2_is_not_yet_supported():
    session = instance()
    session.identify(ServerIdentity(OdooVersion(20, 0, "20.0")), probed("answered", "GET /web/version 200"))
    finding = session.report.capability(Capability.API_JSON2)
    assert finding.state is State.UNKNOWN and finding.evidence[0].kind is EvidenceKind.DOCUMENTED
    gate = session.require(LIST_MODELS)
    assert gate.problem.code is ErrorCode.CAPABILITY_UNKNOWN and gate.problem.capability == "api.json2"


def test_s2_capability_supported_but_a_model_denied():
    session = connected(20)
    assert session.require(LIST_MODELS).decision is Decision.ATTEMPT  # the read is the probe
    # the read fails with Odoo's access error (mapping to confirm on installations in #6)
    session.observe(Problem(ErrorCode.ACCESS_DENIED, "no access", model="ir.model", method="search_read"),
                    error("odoo.exceptions.AccessError"))
    assert session.report.capability(Capability.API_JSON2).state is State.SUPPORTED  # unchanged
    gate = session.require(LIST_MODELS)
    assert gate.decision is Decision.REFUSE and gate.problem.code is ErrorCode.ACCESS_DENIED
    assert (gate.problem.model, gate.problem.method) == ("ir.model", "search_read")
    # a denial on one model says nothing about another
    assert session.require(LIST_MODULES).decision is Decision.ATTEMPT
    assert session.require(list_fields("res.partner")).decision is Decision.ATTEMPT


def test_s2_a_successful_read_is_recorded_for_the_session():
    session = connected(19)
    key = PermissionKey("ir.module.module", "search_read")
    session.record_permission(key, Finding(State.SUPPORTED, (probed("the read succeeded"),)))
    assert session.require(LIST_MODULES).decision is Decision.ALLOW


# ---------------------------------------------------------------- S3: the plan gives no external API
def test_s3_api_unavailable_stays_unknown_and_refuses():
    session = connected(19, json2=False)
    session.observe(Problem(ErrorCode.API_UNAVAILABLE, "no JSON-2 answer", capability="api.json2"),
                    error("POST /json/2/res.users/context_get 403"))
    finding = session.report.capability(Capability.API_JSON2)
    assert finding.state is State.UNKNOWN and finding.evidence[0].kind is EvidenceKind.ERROR
    assert session.require(LIST_MODELS).decision is Decision.REFUSE
    assert session.require(INSTANCE_INFO).decision is Decision.ALLOW  # it can still say what the instance is


# ---------------------------------------------------------------- S4, S5: Odoo 18 and 17
def test_s4_odoo_18_is_identified_but_not_served():
    session = connected(18, json2=False)
    assert session.report.capability(Capability.API_JSON2).state is State.UNSUPPORTED  # documented: from 19
    assert session.require(INSTANCE_INFO).decision is Decision.ALLOW
    gate = session.require(LIST_MODELS)
    assert gate.problem.code is ErrorCode.UNSUPPORTED and "planned" in gate.problem.message


def test_s5_odoo_17_is_out_of_scope_and_21_is_not_assumed():
    assert "outside" in connected(17, json2=False).require(LIST_MODELS).problem.message
    assert "newer" in connected(21).require(LIST_MODELS).problem.message


# ---------------------------------------------------------------- S7, S8: lifecycle
def test_s7_a_refused_key_ends_everything_the_session_knew():
    session = connected(20)
    session.record_permission(PermissionKey("ir.model", "search_read"), Finding(State.SUPPORTED, (probed("ok"),)))
    before = session.generation
    session.observe(Problem(ErrorCode.AUTHENTICATION, "Invalid apikey"), error("401 werkzeug.exceptions.Unauthorized"))
    assert session.generation == before + 1
    assert session.report.identity is None and not session.report.permissions
    assert session.require(LIST_MODELS).problem.code is ErrorCode.CAPABILITY_UNKNOWN
    assert session.last_invalidation == "the key was refused"


def test_s8_refresh_after_groups_changed():
    session = connected(20)
    session.observe(Problem(ErrorCode.ACCESS_DENIED, "no", model="ir.model", method="search_read"),
                    error("odoo.exceptions.AccessError"))
    session.refresh()
    assert session.report.permission(PermissionKey("ir.model", "search_read")).state is State.UNKNOWN
    assert session.report.identity is None  # identified again on the next connection


def test_a_different_server_identity_starts_a_new_generation():
    session = connected(19, user_id=7)
    session.record_permission(PermissionKey("ir.model", "search_read"), Finding(State.SUPPORTED, (probed("ok"),)))
    generation = session.generation
    session.identify(ServerIdentity(OdooVersion(20, 0, "20.0"), 7), probed("answered", "GET /web/version 200"))
    assert session.generation == generation + 1 and not session.report.permissions
    session.identify(ServerIdentity(OdooVersion(20, 0, "20.0"), 7), probed("again"))
    assert session.generation == generation + 1  # the same identity again changes nothing


def test_network_errors_change_nothing():
    session = connected(20)
    before = session.report
    session.observe(Problem(ErrorCode.NETWORK, "timed out"), error("timeout"))
    assert session.report == before


# ---------------------------------------------------------------- policy and output
def test_every_mutating_operation_is_refused():
    write = OperationSpec("records.write", requires=(Capability.API_JSON2,),
                          permission=PermissionKey("res.partner", "write"), mutating=True)
    gate = connected(20).require(write)
    assert gate.decision is Decision.REFUSE and gate.problem.code is ErrorCode.READ_ONLY
    assert connected(20).report.capability(Capability.RECORDS_WRITE).state is State.UNSUPPORTED


def test_the_report_is_json_with_every_capability_and_its_evidence():
    session = connected(20)
    session.observe(Problem(ErrorCode.ACCESS_DENIED, "no", model="ir.model", method="search_read"),
                    error("odoo.exceptions.AccessError"))
    data = json.loads(json.dumps(session.report.to_dict()))
    assert data["target"] == {"kind": "odoo_instance", "locator": "https://erp.example.com", "profile": "staging"}
    assert data["server"] == {"version": "20.0", "series": "20.0", "user_id": 7}
    assert set(data["capabilities"]) == {c.value for c in Capability}
    assert data["capabilities"]["api.json2"]["state"] == "supported"
    assert data["capabilities"]["api.json2"]["evidence"][0]["observed_at"] == "2026-11-28T12:00:00+00:00"
    assert data["permissions"] == [{"model": "ir.model", "method": "search_read", "state": "denied",
                                    "evidence": [{"kind": "error", "detail": "the server refused",
                                                  "ref": "odoo.exceptions.AccessError",
                                                  "observed_at": "2026-11-28T12:00:00+00:00"}]}]


def test_a_refusal_carries_the_evidence_it_rests_on():
    session = instance()
    session.identify(ServerIdentity(OdooVersion(19, 0, "19.0")), probed("answered"))
    problem = session.require(LIST_MODELS).problem
    assert problem.to_dict()["evidence"][0]["ref"] == "D1"
    assert problem.to_dict()["operation"] == "instance.models"
