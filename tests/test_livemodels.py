# SPDX-License-Identifier: GPL-3.0-or-later
"""Window > Odoo models from a running instance (#36): the comparison of the folder's models with the
instance's (core), the live index read through the session gate against the fake JSON-2 server of
tests/test_json2.py (read-only, bounded, one model's fields at a time, denied apart from missing), and
the window choosing an instance and unfolding a model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import wait_for
from fake_odoo import FIXTURES, KEY, FakeOdoo, inspector_for
from turbodoo.core.capabilities import PermissionKey, State
from turbodoo.core.livemodels import (
    LiveField,
    LiveFields,
    LiveIndex,
    Presence,
    Status,
    comparison_lines,
    compare_fields,
    compare_models,
    snake,
    source_fields,
)
from turbodoo.core.models import ModelIndex, declarations
from turbodoo.core.problems import ErrorCode
from turbodoo.services.livemodels import LiveBounds, json2_instances, read_fields, read_index

PARTNER = '''from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    name = fields.Char()
    x_level = fields.Integer()
    secret_note = fields.Char(groups="base.group_system")


class AcmeThing(models.Model):
    _name = "acme.thing"
    _description = "Thing"

    partner_id = fields.Many2one("res.partner")
'''
WRITES = ("create", "write", "unlink", "copy", "execute", "button_", "action_", "read_group", "web_")


def index_of(files: dict[str, tuple[str, str]], order=()) -> ModelIndex:
    decls = []
    for path, (module, text) in files.items():
        found, error = declarations(text, module, path)
        assert error is None
        decls += found
    return ModelIndex.build(decls, order)


def live_of(rows, **kw) -> LiveIndex:
    return LiveIndex.from_rows("dev", "api", rows, **kw)


def row(model, modules="base", **kw):
    return {"model": model, "name": model.title(), "state": "base", "transient": False, "abstract": False,
            "modules": modules, **kw}


# ---------------------------------------------------------------- the comparison (core)
def test_models_present_only_in_the_source_or_in_the_instance():
    index = index_of({"acme/models/partner.py": ("acme", PARTNER)})
    live = live_of([row("res.partner", "base, mail"), row("res.users")],
                   module_states={"base": "installed", "acme": "uninstalled"})
    comparison = compare_models(index, live)
    assert comparison.presence("res.partner") is Presence.BOTH
    thing = comparison.models["acme.thing"]
    assert thing.presence is Presence.SOURCE_ONLY and thing.reason == "module acme is not installed"
    assert comparison.models["res.users"].presence is Presence.INSTANCE_ONLY
    assert "(base)" in comparison.models["res.users"].reason
    assert comparison.counts()[Presence.SOURCE_ONLY] == 1
    assert "only in the source: acme.thing  (module acme is not installed)" in comparison_lines(comparison)[1]
    # installed but the model is not there: not upgraded
    live.module_states["acme"] = "installed"
    assert compare_models(index, live).models["acme.thing"].reason == "module acme is installed: upgrade it"


def test_denied_and_unknown_are_never_missing():
    index = index_of({"acme/models/partner.py": ("acme", PARTNER)})
    denied = compare_models(index, None, denied=True)
    assert denied.denied and {d.presence for d in denied.models.values()} == {Presence.DENIED}
    unread = compare_models(index, None)
    assert {d.presence for d in unread.models.values()} == {Presence.UNKNOWN}
    partial = compare_models(index, live_of([row("res.partner")], truncated=True))
    assert partial.presence("acme.thing") is Presence.UNKNOWN and partial.truncated
    # a model's fields_get refused: its fields are denied, not missing
    fields = compare_fields(index, "res.partner", LiveFields("res.partner", Status.DENIED, message="access_denied"))
    assert {f.presence for f in fields} == {Presence.DENIED}
    # listed in ir.model, but fields_get finds no such model: installed, its code not on the server
    listed = live_of([row("acme.thing", "acme")])
    gone = compare_fields(index, "acme.thing", LiveFields("acme.thing", Status.MISSING), listed)
    assert gone[0].presence is Presence.SOURCE_ONLY and "addons path" in gone[0].reason


def test_fields_compared_with_their_origin():
    index = index_of({"acme/models/partner.py": ("acme", PARTNER)})
    live = live_of([row("res.partner")], module_states={"acme": "installed", "base": "installed"})
    fields = LiveFields("res.partner", Status.LOADED, {
        "name": LiveField("name", "char", "Name", modules=("base",)),
        "parent_id": LiveField("parent_id", "many2one", "Related Company", "res.partner", modules=("base",)),
        "display_name": LiveField("display_name", "char"),
    })
    found = {d.name: d for d in compare_fields(index, "res.partner", fields, live)}
    assert found["name"].presence is Presence.BOTH and not found["name"].differs
    assert found["display_name"].presence is Presence.BOTH and found["display_name"].reason == "added by Odoo"
    assert found["parent_id"].presence is Presence.INSTANCE_ONLY and "(base)" in found["parent_id"].reason
    assert found["x_level"].presence is Presence.SOURCE_ONLY and "upgrade" in found["x_level"].reason
    assert found["secret_note"].presence is Presence.DENIED and "base.group_system" in found["secret_note"].reason
    # the same name with another type: both, and how they differ
    fields = LiveFields("res.partner", Status.LOADED, {"x_level": LiveField("x_level", "char")})
    level = next(d for d in compare_fields(index, "res.partner", fields, live) if d.name == "x_level")
    assert level.presence is Presence.BOTH and level.differs == "type integer here, char in the instance"


def test_the_source_fields_include_parents_and_delegation():
    base = '''from odoo import fields, models


class Mixin(models.AbstractModel):
    _name = "x.mixin"
    note = fields.Text()


class Partner(models.Model):
    _name = "x.partner"
    name = fields.Char()


class User(models.Model):
    _name = "x.user"
    _inherit = ["x.mixin"]
    _inherits = {"x.partner": "partner_id"}
    partner_id = fields.Many2one("x.partner", required=True, ondelete="cascade")
    login = fields.Char()
'''
    index = index_of({"x/models/m.py": ("x", base)})
    found = source_fields(index, "x.user")
    assert set(found) == {"login", "partner_id", "note", "name"}
    assert found["note"].origin == "parent x.mixin" and found["name"].origin == "delegated x.partner"
    assert snake("Many2oneReference") == "many2one_reference" and snake("Html") == "html"


# ---------------------------------------------------------------- the live index, against the fake server
@pytest.fixture
def odoo():
    server = FakeOdoo()
    yield server
    server.close()


def calls(server: FakeOdoo) -> list[str]:
    return [r["path"] for r in server.requests if r["path"].startswith("/json/2/")]


def read_only(server: FakeOdoo) -> None:
    """Metadata only: no method that writes, and no model's records (only ir.* metadata and fields_get)."""
    for path in calls(server):
        model, method = path[len("/json/2/"):].split("/")
        assert not method.startswith(WRITES), path
        assert method in ("fields_get", "context_get") or model in ("ir.model", "ir.model.fields",
                                                                    "ir.module.module"), path


async def test_the_live_index_reads_ir_model_with_its_owners_in_bounded_pages(tmp_path: Path, odoo: FakeOdoo):
    inspector = inspector_for(tmp_path, odoo.url)
    assert json2_instances(inspector) == ["dev"]
    live = (await read_index(inspector, "dev", bounds=LiveBounds(page=2))).value
    assert list(live.models) == ["ir.model", "res.partner", "res.users"] and live.total == 3
    assert live.models["res.partner"].modules == ("base", "mail") and live.user_id == 2 and live.route == "api"
    assert not live.truncated and live.module_states == {"base": "installed", "rpc": "installed"}
    assert set(live.by_module()) == {"base", "mail"}
    reads = [r["body"] for r in odoo.requests if r["path"] == "/json/2/ir.model/search_read"]
    assert [b["offset"] for b in reads] == [0, 2] and all(b["limit"] == 2 for b in reads)
    assert reads[0]["fields"] == ["model", "name", "state", "transient", "abstract", "modules"]
    assert not live.fields and not any("fields_get" in p for p in calls(odoo))  # no field read yet
    bounded = (await read_index(inspector, "dev", bounds=LiveBounds(max_models=2, page=2))).value
    assert len(bounded.models) == 2 and bounded.truncated
    read_only(odoo)
    assert KEY not in json.dumps([r["path"] + json.dumps(r["body"]) for r in odoo.requests])


async def test_one_models_fields_with_the_modules_that_own_them(tmp_path: Path, odoo: FakeOdoo):
    inspector = inspector_for(tmp_path, odoo.url)
    fields = await read_fields(inspector, "dev", "res.partner")
    assert fields.status is Status.LOADED and fields.owners
    assert list(fields.fields) == ["display_name", "name", "parent_id"]
    assert fields.fields["parent_id"].relation == "res.partner" and fields.fields["name"].modules == ("base",)
    owners = next(r["body"] for r in odoo.requests if r["path"] == "/json/2/ir.model.fields/search_read")
    assert owners["domain"] == [["model", "=", "res.partner"]] and owners["fields"] == ["name", "modules"]
    assert calls(odoo).count("/json/2/res.partner/fields_get") == 1  # this model only
    assert (await read_fields(inspector, "dev", "x.nope")).status is Status.MISSING
    read_only(odoo)


async def test_a_refused_model_list_is_denied_and_the_gate_then_fails_closed(tmp_path: Path, odoo: FakeOdoo):
    odoo.override["/json/2/ir.model/search_count"] = (403, FIXTURES["errors"]["access_error"]["body"], {})
    inspector = inspector_for(tmp_path, odoo.url)
    outcome = await read_index(inspector, "dev")
    assert outcome.problems[0].code is ErrorCode.ACCESS_DENIED
    session = inspector.session("dev").route("api")
    assert session.report.permission(PermissionKey("ir.model", "search_read")).state is State.DENIED
    before = len(odoo.requests)
    again = await read_index(inspector, "dev")
    assert again.problems[0].code is ErrorCode.ACCESS_DENIED and len(odoo.requests) == before  # no call


async def test_refused_fields_are_denied_and_unreadable_owners_leave_the_fields(tmp_path: Path, odoo: FakeOdoo):
    odoo.override["/json/2/res.users/fields_get"] = (403, FIXTURES["errors"]["access_error"]["body"], {})
    odoo.override["/json/2/ir.model.fields/search_count"] = (403, FIXTURES["errors"]["access_error"]["body"], {})
    inspector = inspector_for(tmp_path, odoo.url)
    denied = await read_fields(inspector, "dev", "res.users")
    assert denied.status is Status.DENIED and "access_denied" in denied.message
    before = len(odoo.requests)
    assert (await read_fields(inspector, "dev", "res.users")).status is Status.DENIED
    assert len(odoo.requests) == before  # refused by the gate, not asked again
    partner = await read_fields(inspector, "dev", "res.partner")
    assert partner.status is Status.LOADED and not partner.owners and partner.fields["name"].modules is None
    asked = calls(odoo).count("/json/2/ir.model.fields/search_count")
    await read_fields(inspector, "dev", "res.partner")
    assert calls(odoo).count("/json/2/ir.model.fields/search_count") == asked  # the gate remembers


async def test_without_a_json2_route_nothing_is_read(tmp_path: Path, odoo: FakeOdoo):
    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True)
    settings = {"schema": 1, "instances": {"shell": {"database": "acme", "routes": [
        {"name": "sh", "kind": "odoo_shell", "python": "python3", "odoo_bin": "odoo-bin", "config": "odoo.conf"}]}}}
    (root / ".turbodoo" / "settings.json").write_text(json.dumps(settings))
    from turbodoo.services import settings as store
    from turbodoo.services.credentials import Secrets
    from turbodoo.services.instances import Inspector

    inspector = Inspector(store.open_run(root).value, Secrets(environ={}), interactive=False)
    assert json2_instances(inspector) == []
    outcome = await read_index(inspector, "shell")
    assert outcome.problems[0].code is ErrorCode.NO_ROUTE


# ---------------------------------------------------------------- the window
@pytest.mark.timeout(90)
async def test_the_models_window_compares_the_folder_with_an_instance(tmp_path: Path, odoo: FakeOdoo):
    from textual_vision.constants import Command

    from turbodoo.services.credentials import Secrets
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.models import CM_MODELS, CM_MODELS_SOURCE, ModelsWindow, SourceDialog

    inspector_for(tmp_path, odoo.url)
    folder = (tmp_path / "ws").resolve()
    (folder / "acme" / "models").mkdir(parents=True)
    (folder / "acme" / "__manifest__.py").write_text("{'name': 'Acme', 'depends': ['base']}\n")
    (folder / "acme" / "__init__.py").write_text("from . import models\n")
    (folder / "acme" / "models" / "__init__.py").write_text("from . import partner\n")
    (folder / "acme" / "models" / "partner.py").write_text(PARTNER)
    app = TurbodooApp(folder)
    app.secrets = Secrets(environ={"ODOO_KEY": KEY})
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_for(pilot, lambda: app.opened is not None and app.opened.root == folder, what="the workspace")
        app.run_command(CM_MODELS)
        await wait_for(pilot, lambda: app.models_window() is not None, what="the window")
        window: ModelsWindow = app.models_window()
        await wait_for(pilot, lambda: any("acme.thing" in t for t in window.lines), what="the folder's models")
        folder_lines = list(window.lines)
        assert not any("[" in t and "only in" in t for t in folder_lines)  # no instance: as before
        assert not odoo.requests
        window.models_tree.focus()
        await pilot.press("ctrl+e")
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), SourceDialog)
                       and app.screen.dialog.is_mounted, what="the source dialog")
        dialog = app.screen.dialog
        assert dialog.choices == [("folder", None), ("both", "dev"), ("instance", "dev")]
        await pilot.press("down")
        dialog.end_modal(Command.OK)
        await wait_for(pilot, lambda: any("Instance dev" in t for t in window.lines), what="the comparison")
        text = "\n".join(window.lines)
        assert "acme.thing  Thing  [only in the source: module acme is not on the server]" in text
        assert "Only in the instance: 2 models" in text and "as user 2 through route api" in text
        assert "res.partner  (extends)" in text and "res.partner  (extends)  [" not in text  # in both
        assert not any("fields_get" in p for p in calls(odoo))  # nothing unfolded: no field read
        # unfold res.partner: its fields are read then, from the instance, and compared
        tree = window.models_tree
        node = next(line.path[-1] for line in tree._tree_lines if str(line.path[-1].label).startswith("res.partner"))
        tree.move_cursor(node)
        await pilot.press("right")
        await wait_for(pilot, lambda: any("Only in the instance (1)" in t for t in window.lines), what="the fields")
        await pilot.press("right", "right")  # into the model, onto its first group: Fields
        await pilot.press("down", "right")   # Fields unfolded
        group = next(n for n in node.children if str(n.label).startswith("Only in the instance"))
        group.expand()
        await pilot.pause()
        text = "\n".join(window.lines)
        assert "x_level: Integer  [acme]  [only in the source" in text
        assert "secret_note: Char  [acme]  [denied: restricted to base.group_system" in text
        assert "parent_id: many2one → res.partner" in text and "defined outside the folder (base)" in text
        assert calls(odoo).count("/json/2/res.partner/fields_get") == 1
        assert KEY not in text
        # the instance alone: its models by module, a model's fields on unfolding
        app.run_command(CM_MODELS_SOURCE)
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), SourceDialog)
                       and app.screen.dialog.is_mounted, what="the source dialog")
        await pilot.press("down", "down")
        app.screen.dialog.end_modal(Command.OK)
        await wait_for(pilot, lambda: window.source == "instance" and any("3 models, as user" in t
                                                                         for t in window.lines), what="live")
        assert [str(n.label) for n in tree.root.children][:2] == ["base  3 models", "mail  1 models"]
        tree.root.children[0].expand()
        await pilot.pause()
        node = next(line.path[-1] for line in tree._tree_lines if str(line.path[-1].label).startswith("res.users"))
        tree.move_cursor(node)
        await pilot.press("right")
        await wait_for(pilot, lambda: any("Relations (1)" in t for t in window.lines), what="res.users's fields")
        next(n for n in node.children if str(n.label) == "Relations (1)").expand()
        await wait_for(pilot, lambda: any("partner_id → res.partner  [many2one]" in t for t in window.lines),
                       what="res.users's relations")
        assert any(t.strip().startswith("model · in base") for t in window.lines)
        assert "acme.thing" not in "\n".join(window.lines)
        read_only(odoo)
