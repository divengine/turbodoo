# SPDX-License-Identifier: GPL-3.0-or-later
"""OQL through the JSON-2 route (docs/architecture/oql.md, step 2), against the fake Odoo of tests/fake_odoo.py:
pages and groups, the functions' context, the gate for changes (``writes``, trust, confirmation), previews, the
change on the previewed ids only, the journal and Undo's statements. Synthetic records only."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

from fake_odoo import KEY, FakeOdoo, inspector_for
from turbodoo.core.capabilities import PermissionKey, State
from turbodoo.core.oql import MAX_CHANGE, OqlError, cell
from turbodoo.core.problems import ErrorCode
from turbodoo.services.oql import Journal, OqlSession, state_folder, today_in, undo_text

NOW = datetime(2026, 12, 23, 23, 30, 0)  # UTC: already the 24th in Brussels


def field(kind: str, relation: str | None = None) -> dict:
    return {"type": kind, "string": kind, "relation": relation, "required": False, "readonly": False, "store": True}


def seeded(server: FakeOdoo) -> FakeOdoo:
    server.fields["res.partner"] = {"name": field("char"), "email": field("char"), "display_name": field("char"),
                                    "active": field("boolean"), "credit_limit": field("float"),
                                    "country_id": field("many2one", "res.country"),
                                    "child_ids": field("one2many", "res.partner")}
    server.fields["res.country"] = {"name": field("char"), "code": field("char"), "display_name": field("char")}
    server.records["res.country"] = [{"id": 1, "name": "Suriname", "code": "SR"},
                                     {"id": 2, "name": "Netherlands", "code": "NL"}]
    server.records["res.partner"] = [
        {"id": 10, "name": "Anna", "email": "anna@old.example", "active": True, "credit_limit": 100.0, "country_id": 1},
        {"id": 11, "name": "Bert", "email": None, "active": True, "credit_limit": 50.0, "country_id": 1},
        {"id": 12, "name": "Carla", "email": "carla@old.example", "active": True, "credit_limit": 0.0,
         "country_id": 2},
        {"id": 13, "name": "Dirk", "email": "dirk@new.example", "active": False, "credit_limit": 10.0,
         "country_id": None},
    ]
    return server


@pytest.fixture
def odoo():
    server = seeded(FakeOdoo())
    yield server
    server.close()


def session(tmp_path: Path, server: FakeOdoo, *, writes: bool = True, trusted: bool = True) -> OqlSession:
    inspector = inspector_for(tmp_path, server.url, writes=writes, trusted=trusted)
    return OqlSession(inspector, "dev", journal=Journal(tmp_path / "journal"), clock=lambda: NOW)


async def planned(oql: OqlSession, text: str):
    (statement,) = oql.statements(text)
    outcome = await oql.plan(statement)
    assert outcome.ok, outcome.problems
    return outcome.value


def calls(server: FakeOdoo) -> list[str]:
    return [r["path"].rsplit("/", 2)[-2] + "/" + r["path"].rsplit("/", 1)[-1]
            for r in server.requests if r["path"].startswith("/json/2/")]


# ------------------------------------------------------------------ reads

async def test_a_select_reads_pages_through_web_search_read(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "SELECT name, country_id.code, country_id FROM res.partner WHERE active "
                              "ORDER BY name DESC")
    page = (await oql.rows(plan, 0, 2)).value
    assert [[cell(plan, row, c) for c in plan.columns] for row in page.rows] == [
        ["Carla", "NL", "Netherlands"], ["Bert", "SR", "Suriname"]]
    assert page.total == 3 and page.more
    rest = (await oql.rows(plan, 2, 2)).value
    assert [cell(plan, r, plan.columns[0]) for r in rest.rows] == ["Anna"] and not rest.more
    assert page.where.to_dict() == {"instance": "dev", "route": "api", "database": "acme", "version": "19.0",
                                    "user_id": 2, "login": "api@example.com"}


async def test_limit_and_offset_bound_the_pages(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "SELECT name FROM res.partner ORDER BY name LIMIT 2 OFFSET 1")
    page = (await oql.rows(plan, 0, 200)).value
    assert [cell(plan, r, plan.columns[0]) for r in page.rows] == ["Bert", "Carla"]
    assert page.total == 2 and not page.more
    assert (await oql.rows(plan, 2, 200)).value.rows == ()


async def test_groups_and_counts(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "SELECT country_id, COUNT(*), SUM(credit_limit) FROM res.partner WHERE active "
                              "GROUP BY country_id ORDER BY COUNT(*) DESC")
    rows = (await oql.rows(plan)).value.rows
    assert [[cell(plan, r, c) for c in plan.columns] for r in rows] == [["Suriname", 2, 150.0],
                                                                         ["Netherlands", 1, 0.0]]
    count = await planned(oql, "SELECT COUNT(*) FROM res.partner WHERE email ILIKE 'old'")
    assert (await oql.rows(count)).value.rows == ({"__count": 2},)


async def test_functions_use_the_api_users_time_zone_and_company(tmp_path, odoo):
    odoo.fields["res.partner"]["create_date"] = field("date")
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "SELECT name FROM res.partner WHERE create_date >= today(-1) AND id != uid() "
                              "AND country_id = company()")
    yesterday = "2026-12-23" if oql.zone == "Europe/Brussels" else "2026-12-22"  # UTC: a Python without tz data
    assert plan.functions == (("today(-1)", yesterday), ("uid()", 2), ("company()", 1))


def test_today_falls_back_to_utc_without_a_known_zone():
    assert today_in(NOW, "Europe/Brussels")[0].isoformat() in ("2026-12-24", "2026-12-23")  # 2nd: no tzdata here
    assert today_in(NOW, "Not/AZone") == (NOW.date(), "UTC")
    assert today_in(NOW, None) == (NOW.date(), "UTC")


async def test_wrong_names_are_errors_of_the_statement(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    (statement,) = oql.statements("SELECT nmae FROM res.partner")
    with pytest.raises(OqlError) as caught:
        await oql.plan(statement)
    assert caught.value.suggestions == ("name",)
    (statement,) = oql.statements("SELECT name FROM x.nope")
    with pytest.raises(OqlError, match="unknown model 'x.nope'"):
        await oql.plan(statement)


async def test_a_refused_read_is_recorded_on_its_route(tmp_path, odoo):
    odoo.denied.add(("res.partner", "web_search_read"))
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "SELECT name FROM res.partner")
    outcome = await oql.rows(plan)
    assert not outcome.ok and outcome.problems[0].code is ErrorCode.ACCESS_DENIED
    report = oql.inspector.session("dev").route("api").report
    assert report.permission(PermissionKey("res.partner", "web_search_read")).state is State.DENIED
    before = len(odoo.requests)
    assert not (await oql.rows(plan)).ok and len(odoo.requests) == before  # refused without a call


# ------------------------------------------------------------------ the gate for changes

async def test_without_writes_a_change_is_refused_before_any_read(tmp_path, odoo):
    oql = session(tmp_path, odoo, writes=False)
    plan = await planned(oql, "UPDATE res.partner SET active = FALSE WHERE id = 10")
    before = calls(odoo)
    outcome = await oql.preview(plan)
    assert not outcome.ok and outcome.problems[0].code is ErrorCode.READ_ONLY
    assert calls(odoo) == before


async def test_writes_in_an_untrusted_workspace_are_refused(tmp_path, odoo):
    oql = session(tmp_path, odoo, trusted=False)
    plan = await planned(oql, "DELETE FROM res.partner WHERE id = 10")
    assert (await oql.preview(plan)).problems[0].code is ErrorCode.NOT_TRUSTED


async def test_nothing_is_written_without_the_confirmation_of_a_preview(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET active = FALSE WHERE id = 10")
    outcome = await oql._send(plan.change([10]))  # what a careless caller would do
    assert not outcome.ok and outcome.problems[0].code is ErrorCode.READ_ONLY
    assert "write" not in " ".join(calls(odoo))


# ------------------------------------------------------------------ previews and changes

async def test_update_previews_then_changes_the_previewed_ids_only(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET active = FALSE, country_id = 2 WHERE email ILIKE '@old'")
    preview = (await oql.preview(plan)).value
    assert preview.total == 2 and preview.ids == (10, 12)
    assert preview.records == ({"id": 10, "display_name": "Anna", "active": True, "country_id": [1, "Suriname"]},
                               {"id": 12, "display_name": "Carla", "active": True, "country_id": [2, "Netherlands"]})
    assert preview.fields == {"active": "boolean", "country_id": "many2one"}
    # a record that starts to match after the preview is not touched: the domain is not evaluated again
    odoo.records["res.partner"][3]["email"] = "dirk@old.example"
    applied = (await oql.apply(preview)).value
    assert applied.ids == (10, 12)
    rows = {r["id"]: r for r in odoo.records["res.partner"]}
    assert (rows[10]["active"], rows[12]["active"], rows[13]["active"]) == (False, False, False)
    assert rows[10]["country_id"] == 2 and rows[13]["country_id"] is None
    assert calls(odoo)[-1] == "res.partner/write"
    entry = Journal.read(applied.journal)
    assert entry["status"] == "done" and entry["ids"] == [10, 12] and entry["values"] == {"active": False,
                                                                                            "country_id": 2}


async def test_a_preview_is_used_once(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET name = 'X' WHERE id = 11")
    preview = (await oql.preview(plan)).value
    assert (await oql.apply(preview)).ok
    again = await oql.apply(preview)
    assert not again.ok and "already used" in again.problems[0].message


async def test_delete_needs_the_typed_count_and_cannot_be_undone(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "DELETE FROM res.partner WHERE active = FALSE")
    preview = (await oql.preview(plan)).value
    assert preview.ids == (13,) and preview.records == ({"id": 13, "display_name": "Dirk"},)
    refused = await oql.apply(preview, typed_count=2)
    assert not refused.ok and "type 1" in refused.problems[0].message
    preview = (await oql.preview(plan)).value
    applied = (await oql.apply(preview, typed_count=1)).value
    assert [r["id"] for r in odoo.records["res.partner"]] == [10, 11, 12]
    entry = Journal.read(applied.journal)
    assert entry["deleted"] == [{"id": 13, "display_name": "Dirk"}] and undo_text(entry) is None


async def test_insert_creates_and_its_undo_deletes_what_it_created(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "INSERT INTO res.partner (name, country_id) VALUES ('Eva', 1), ('Fons', NULL)")
    preview = (await oql.preview(plan)).value
    assert preview.count == 2 and preview.ids == ()
    applied = (await oql.apply(preview)).value
    assert applied.ids == (14, 15)
    entry = Journal.read(applied.journal)
    assert entry["created"] == [14, 15]
    assert undo_text(entry).splitlines()[1] == "DELETE FROM res.partner WHERE id IN (14, 15);"


async def test_the_undo_of_an_update_puts_back_the_old_values(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET email = 'x@new.example', active = FALSE, country_id = NULL "
                              "WHERE id IN (10, 11, 13)")
    applied = (await oql.apply((await oql.preview(plan)).value)).value
    text = undo_text(Journal.read(applied.journal))
    assert text.splitlines()[1:] == [
        "UPDATE res.partner SET email = 'anna@old.example', active = TRUE, country_id = 1 WHERE id IN (10);",
        "UPDATE res.partner SET email = NULL, active = TRUE, country_id = 1 WHERE id IN (11);",
        "UPDATE res.partner SET email = 'dirk@new.example', active = FALSE, country_id = NULL WHERE id IN (13);",
    ]
    (undo,) = oql.statements(text.splitlines()[1])  # the undo is OQL, with its own preview
    assert (await oql.plan(undo)).ok


async def test_too_many_records_are_refused_at_the_preview(tmp_path, odoo):
    odoo.records["res.partner"] += [{"id": 100 + i, "name": f"p{i}", "active": True} for i in range(MAX_CHANGE)]
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET active = FALSE WHERE active")
    outcome = await oql.preview(plan)
    assert not outcome.ok and f"at most {MAX_CHANGE}" in outcome.problems[0].message
    limited = await planned(oql, "UPDATE res.partner SET active = FALSE WHERE active LIMIT 5")
    assert len((await oql.preview(limited)).value.ids) == 5


async def test_a_change_odoo_refuses_changes_nothing_and_is_journaled_as_failed(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET name = 'X' WHERE id = 12")
    preview = (await oql.preview(plan)).value
    odoo.records["res.partner"] = [r for r in odoo.records["res.partner"] if r["id"] != 12]  # deleted meanwhile
    outcome = await oql.apply(preview)
    assert not outcome.ok
    (path,) = oql.journal.entries()
    entry = Journal.read(path)
    assert entry["status"] == "failed" and "Record does not exist" in entry["problem"]
    assert undo_text(entry) is None


async def test_access_refused_on_write_is_recorded_and_refused_next_time(tmp_path, odoo):
    odoo.denied.add(("res.partner", "write"))
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET name = 'X' WHERE id = 12")
    outcome = await oql.apply((await oql.preview(plan)).value)
    assert outcome.problems[0].code is ErrorCode.ACCESS_DENIED
    assert (await oql.preview(plan)).problems[0].code is ErrorCode.ACCESS_DENIED  # the gate knows now


# ------------------------------------------------------------------ the journal

async def test_the_journal_holds_no_secret_and_only_the_user_reads_it(tmp_path, odoo):
    oql = session(tmp_path, odoo)
    plan = await planned(oql, "UPDATE res.partner SET name = 'X' WHERE id = 12")
    applied = (await oql.apply((await oql.preview(plan)).value)).value
    assert KEY not in applied.journal.read_text(encoding="utf-8")
    if sys.platform != "win32":
        assert oct(os.stat(applied.journal).st_mode & 0o777) == "0o600"
    entry = json.loads(applied.journal.read_text(encoding="utf-8"))
    assert entry["instance"] == "dev" and entry["database"] == "acme" and entry["login"] == "api@example.com"


def test_old_entries_are_pruned(tmp_path):
    journal = Journal(tmp_path / "j")
    journal.folder.mkdir()
    for name in ("20261101T000000-aaaaaa-update.json", "20261220T000000-bbbbbb-delete.json"):
        (journal.folder / name).write_text("{}")
    assert journal.prune(NOW) == 1
    assert [p.name for p in journal.entries()] == ["20261220T000000-bbbbbb-delete.json"]


def test_undo_is_a_private_file_beside_the_journal_and_is_pruned_with_it(tmp_path):
    journal = Journal(tmp_path / "j")
    old = journal.undo_file({"time": "2026-11-01 00:00:00"}, "UPDATE a SET b = 1 WHERE id IN (1);\n")
    new = journal.undo_file({"time": "2026-12-20 10:11:12"}, "x")
    assert new.name == "undo-20261220T101112.oql" and old.read_text() == "UPDATE a SET b = 1 WHERE id IN (1);\n"
    if sys.platform != "win32":
        assert new.stat().st_mode & 0o777 == 0o600
    assert journal.entries() == []  # Undo's files are not entries
    journal.prune(NOW)
    assert not old.exists() and new.exists()


def test_the_state_folder_is_outside_the_workspace():
    assert state_folder({"XDG_STATE_HOME": "/s"}, "linux") == Path("/s/turbodoo")
    assert state_folder({"LOCALAPPDATA": "C:/Users/u/AppData/Local"}, "win32") == \
        Path("C:/Users/u/AppData/Local/turbodoo")
