# SPDX-License-Identifier: GPL-3.0-or-later
"""The Odoo shell's assistant, first step (docs/architecture/shell-assistant.md): the rows of each source and
what each button writes, always one line, names checked and values quoted."""

from __future__ import annotations

import pytest

from turbodoo.core.livemodels import LiveField, LiveFields, LiveIndex, Status
from turbodoo.core.models import ModelIndex, declarations
from turbodoo.core.shellpicks import (
    Insert,
    NotWritable,
    folder_fields,
    folder_models,
    insertion,
    live_fields,
    live_models,
)

BASE = '''from odoo import fields, models


class Thread(models.AbstractModel):
    _name = "mail.thread"
    _description = "Discussions"

    message_ids = fields.One2many("mail.message", "res_id", "Messages")


class Order(models.Model):
    _name = "acme.order"
    _description = "Order"
    _inherit = ["mail.thread"]

    name = fields.Char("Reference")
    partner_id = fields.Many2one("res.partner", string="Customer")
    state = fields.Selection([("draft", "Draft"), ("done", "Done")], string="Status")
    kind = fields.Selection(selection="_kinds")
    total = fields.Float(compute="_compute_total")
'''
EXTENSION = '''from odoo import fields, models


class Order(models.Model):
    _inherit = "acme.order"

    state = fields.Selection(selection_add=[("cancel", "Cancelled"), ("draft", "Again")])
'''


def index() -> ModelIndex:
    decls = []
    for path, module, text in (("acme/models/order.py", "acme", BASE), ("acme_x/models/order.py", "acme_x", EXTENSION)):
        found, error = declarations(text, module, path)
        assert error is None
        decls += found
    return ModelIndex.build(decls, ["acme", "acme_x"])


def test_the_folder_s_fields_with_their_values_parents_and_odoo_s_own():
    built = index()
    assert [m.name for m in folder_models(built)] == ["acme.order", "mail.thread"]
    found = {f.name: f for f in folder_fields(built, "acme.order")}
    state = found["state"]
    assert state.type == "selection" and state.label == "Status"
    # the extension's selection_add appends what is new; a key already there keeps its first label
    assert state.selection == (("draft", "Draft"), ("done", "Done"), ("cancel", "Cancelled"))
    assert state.where == "acme_x acme_x/models/order.py:7"  # the last declaration, as Odoo keeps it
    assert found["kind"].selection is None  # a method: not guessed
    assert found["partner_id"].relational and found["partner_id"].relation == "res.partner"
    assert found["total"].computed == "_compute_total" and "computed by _compute_total" in found["total"].details()
    assert found["message_ids"].note == "from mail.thread" and found["message_ids"].relation == "mail.message"
    assert found["create_uid"].note == "automatic" and found["create_uid"].relation == "res.users"
    assert found["name"].required is None  # the source did not say: neither required nor optional
    assert folder_fields(built, "res.partner") is None


def test_an_instance_s_fields_with_their_selection():
    live = LiveIndex.from_rows("dev", "api", [{"model": "acme.order", "name": "Order", "modules": "acme"},
                                              {"model": "bad model", "name": "x"}])
    assert [(m.name, m.module) for m in live_models(live)] == [("acme.order", "acme")]
    rows = {"state": {"name": "state", "type": "selection", "string": "Status", "required": True,
                      "selection": [["draft", "Draft"], ["done", "Done"]]},
            "priority": {"name": "priority", "type": "selection", "selection": [[1, "Low"], [True, "x"]]},
            "id": {"name": "id", "type": "integer", "readonly": True},
            "note": {"name": "note", "type": "char", "selection": [["a", "A"]]}}
    fields = {name: LiveField.from_row(row) for name, row in rows.items()}
    assert fields["state"].selection == (("draft", "Draft"), ("done", "Done"))
    assert fields["priority"].selection is None  # not the shape fields_get gives: nothing offered
    assert fields["note"].selection is None      # only a selection field has values
    found = {f.name: f for f in live_fields(LiveFields("acme.order", Status.LOADED, fields))}
    assert found["state"].required is True and found["id"].note == "automatic" and found["id"].readonly


def test_what_each_button_writes_is_one_line():
    path = ["partner_id", "country_id"]
    assert insertion(Insert.NAME, "sale.order", path) == "country_id"
    assert insertion(Insert.PATH, "sale.order", path) == "partner_id.country_id"
    assert insertion(Insert.MODEL, "sale.order", path) == "env['sale.order']"
    assert insertion(Insert.MODEL_NAME, "sale.order") == "'sale.order'"
    assert insertion(Insert.VALUE, "sale.order", ["state"], "draft") == "'draft'"
    assert insertion(Insert.VALUE, "sale.order", ["priority"], 3) == "3"
    # a value cannot end the line or close the quote
    for value in ("it's", 'say "x"', "a\nb\rc", "\x1b[201~"):
        text = insertion(Insert.VALUE, "sale.order", ["state"], value)
        assert eval(text) == value and "\n" not in text and "\r" not in text and "\x1b" not in text  # noqa: S307


@pytest.mark.parametrize(("what", "model", "path", "value"), [
    (Insert.MODEL, "x'];import os;#", [], None),
    (Insert.PATH, "sale.order", ["partner_id", "x; import os"], None),
    (Insert.NAME, "sale.order", [], None),
    (Insert.VALUE, "sale.order", ["state"], None),
    (Insert.VALUE, "sale.order", ["state"], True),
])
def test_what_cannot_be_written_is_refused(what, model, path, value):
    with pytest.raises(NotWritable):
        insertion(what, model, path, value)
