# SPDX-License-Identifier: GPL-3.0-or-later
"""Add model to module and Add fields: minimal edits of an existing module per Odoo series, the files they
refuse to edit, the apply that writes only what was previewed, and the dialogs in the IDE."""

from __future__ import annotations

import ast
import csv
import difflib
import io
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from helpers import wait_for
from turbodoo.core import odoo_edit as edit
from turbodoo.core.odoo_edit import EditRefused, FieldSpec, ModelSpec
from turbodoo.core.odoo_scaffold import ModuleSpec, module_files
from turbodoo.services import rad


def _module(series: str = "19.0", **changes) -> dict[str, str]:
    spec = ModuleSpec(name="library", title="Library", series=series, model="library.book", author="Tests",
                      **changes)
    return {f.path.split("/", 1)[1]: f.text for f in module_files(spec)}


def _only_added(before: str, after: str) -> bool:
    """Every line of ``before`` is still in ``after``, in order, and nothing between them changed."""
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines(), autojunk=False)
    return all(tag in ("equal", "insert") for tag, *_ in matcher.get_opcodes())


def _apply(files: dict[str, str], plan: edit.Plan) -> dict[str, str]:
    out = dict(files)
    for change in plan.changes:
        assert out.get(change.path) == change.before
        out[change.path] = change.after
    return out


# ------------------------------------------------------------ core: the small edits
def test_an_import_is_appended_once():
    assert edit.add_import("", "book") == "from . import book\n"
    assert edit.add_import("from . import a", "book") == "from . import a\nfrom . import book\n"
    assert edit.add_import("from . import a, book\n", "book") == "from . import a, book\n"
    assert edit.add_import("from .book import Book\n", "book") == "from .book import Book\n"
    assert edit.add_import("from . import a\r\n", "b") == "from . import a\r\nfrom . import b\r\n"
    with pytest.raises(EditRefused, match="not valid Python"):
        edit.add_import("from . import (\n", "b")


MANIFEST = """# a comment kept
{
    'name': 'Library',
    'version': '19.0.1.0.0',
    'data': [
        'security/ir.model.access.csv',  # rights first
        'views/library_book_views.xml',
        'data/demo.xml'
    ],
    'license': 'LGPL-3',
}
"""


def test_manifest_entries_go_next_to_their_kind_and_only_once():
    text = edit.add_data(MANIFEST, ["views/library_author_views.xml"], "19.0")
    assert ast.literal_eval(text)["data"] == ["security/ir.model.access.csv", "views/library_book_views.xml",
                                              "views/library_author_views.xml", "data/demo.xml"]
    assert "# a comment kept" in text and "# rights first" in text
    assert edit.add_data(text, ["views/library_author_views.xml"], "19.0") == text  # idempotent
    # after the last entry, which had no comma
    text = edit.add_data(MANIFEST, ["data/more.xml"], "19.0")
    assert ast.literal_eval(text)["data"][-2:] == ["data/demo.xml", "data/more.xml"]
    # a first access file: at the start for Odoo 19, at the end for Odoo 20
    bare = "{'name': 'x', 'data': ['views/a.xml', 'views/b.xml']}\n"
    assert ast.literal_eval(edit.add_data(bare, ["security/ir.model.access.csv"], "19.0"))["data"][0] == \
        "security/ir.model.access.csv"
    assert ast.literal_eval(edit.add_data(bare, ["security/ir.access.csv"], "20.0"))["data"][-1] == \
        "security/ir.access.csv"
    # no data yet: a new key before the closing brace, the rest untouched
    none = "{\n    'name': 'x',\n    'license': 'LGPL-3'\n}\n"
    text = edit.add_data(none, ["security/ir.access.csv", "views/a.xml"], "20.0")
    assert ast.literal_eval(text) == {"name": "x", "license": "LGPL-3",
                                      "data": ["views/a.xml", "security/ir.access.csv"]} or \
        ast.literal_eval(text)["data"] == ["security/ir.access.csv", "views/a.xml"]
    assert text.startswith("{\n    'name': 'x',\n    'license': 'LGPL-3',\n")
    empty = "{'name': 'x', 'data': []}\n"
    assert ast.literal_eval(edit.add_data(empty, ["views/a.xml"], "19.0"))["data"] == ["views/a.xml"]


@pytest.mark.parametrize("text, why", [
    ("{'name': 'x', 'data': DATA}\n", "not a literal"),
    ("{'name': 'x', 'data': ['a.xml'] + ['b.xml']}\n", "not a literal"),
    ("{'name': 'x', 'data': ('a.xml',)}\n", "not a list"),
    ("MANIFEST = {'name': 'x'}\n", "not a literal"),
    ("['a']\n", "not a dictionary"),
])
def test_a_manifest_that_is_not_a_literal_list_is_refused(text: str, why: str):
    with pytest.raises(EditRefused, match=why):
        edit.add_data(text, ["views/a.xml"], "19.0")


@pytest.mark.parametrize("series, header", [
    ("19.0", "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink"),
    ("20.0", "id,name,model_id,group_id/id,operation,domain"),
])
def test_access_rows_follow_the_series_and_the_files_header(series: str, header: str):
    new = edit.add_access_row(None, "library.author", series)
    assert new.splitlines()[0] == header
    again = edit.add_access_row(new, "library.author", series)
    assert again == new  # the row is there: unchanged
    both = edit.add_access_row(new, "library.shelf", series)
    rows = list(csv.reader(io.StringIO(both)))
    assert both.startswith(new) and [r[0] for r in rows[1:]] == ["access_library_author_user",
                                                                 "access_library_shelf_user"]
    assert rows[2][2] == ("model_library_shelf" if series == "19.0" else "library.shelf")
    # columns in another order (Odoo reads them by name): the row follows the file's header
    swapped = "id,model_id:id,name,group_id:id,perm_read,perm_write,perm_create,perm_unlink\na,model_a,a,g,1,0,0,0"
    if series == "19.0":
        row = list(csv.reader(io.StringIO(edit.add_access_row(swapped, "x.y", series))))[-1]
        assert row[:3] == ["access_x_y_user", "model_x_y", "x.y.user"]
    with pytest.raises(EditRefused, match="header"):
        edit.add_access_row("foo,bar\n1,2\n", "x.y", series)


def test_series_from_the_manifest_version():
    assert edit.series_of("{'version': '19.0.1.0.0'}") == "19.0"
    assert edit.series_of("{'version': '20.0.2.1.0'}") == "20.0"
    assert edit.series_of("{'version': '1.0'}") is None  # a choice in the dialog
    assert edit.series_of("{'version': '17.0.1.0.0'}") is None
    assert edit.series_of("not a manifest") is None


# ------------------------------------------------------------ core: add a model
@pytest.mark.parametrize("series, access", [("19.0", "security/ir.model.access.csv"),
                                            ("20.0", "security/ir.access.csv")])
def test_a_new_model_in_an_existing_module(series: str, access: str):
    files = _module(series)
    plan = edit.add_model(files, ModelSpec("library.author", title="Author"), series)
    assert [c.path for c in plan.changes] == ["__manifest__.py", "models/__init__.py", access,
                                              "models/library_author.py", "views/library_author_views.xml"]
    assert [c.before is None for c in plan.changes] == [False, False, False, True, True]
    after = _apply(files, plan)
    for path, text in after.items():
        edit.validate(path, text)
    assert after["models/__init__.py"] == "from . import library_book\nfrom . import library_author\n"
    data = ast.literal_eval(after["__manifest__.py"])["data"]
    views = ["views/library_book_views.xml", "views/library_author_views.xml"]
    assert data == ([access, *views] if series == "19.0" else [*views, access])
    rows = list(csv.reader(io.StringIO(after[access])))
    assert after[access].startswith(files[access]) and len(rows) == 3
    menu = ET.fromstring(after["views/library_author_views.xml"]).find("menuitem[@id='menu_library_author']")
    assert menu.get("parent") == "menu_root"  # under the module's own top menu
    assert "class LibraryAuthor(models.Model):" in after["models/library_author.py"]
    # only the lines added: every line of the edited files is still there, in order
    for change in plan.changes:
        if change.before is not None:
            assert _only_added(change.before, change.after), change.path
    diff = edit.diff_text(plan)
    assert "diff --git a/models/library_author.py b/models/library_author.py\nnew file mode" in diff
    assert "+from . import library_author" in diff

    # the same again: refused, nothing written over
    with pytest.raises(EditRefused, match="already exists"):
        edit.add_model(after, ModelSpec("library.author"), series)
    with pytest.raises(EditRefused, match="already declared"):
        edit.add_model({**after, "models/other.py": "class A:\n    _name = 'library.shelf'\n"},
                       ModelSpec("library.shelf"), series)
    with pytest.raises(EditRefused, match="dotted"):
        edit.add_model(files, ModelSpec("Author"), series)


def test_an_extension_has_its_file_and_import_only():
    files = _module("19.0")
    plan = edit.add_model(files, ModelSpec("res.partner", inherit=True), "19.0")
    assert [c.path for c in plan.changes] == ["models/__init__.py", "models/res_partner.py"]
    assert "_inherit = 'res.partner'" in plan.changes[1].after and "_name" not in plan.changes[1].after
    assert plan.notes  # its views are not generated: said so


def test_a_module_without_models_or_menus():
    files = {"__manifest__.py": "{'name': 'x', 'version': '20.0.1.0.0', 'depends': ['base']}\n",
             "__init__.py": ""}
    plan = edit.add_model(files, ModelSpec("x.thing"), "20.0")
    after = _apply(files, plan)
    assert after["__init__.py"] == "from . import models\n"
    assert after["models/__init__.py"] == "from . import x_thing\n"
    assert ast.literal_eval(after["__manifest__.py"])["data"] == ["views/x_thing_views.xml", "security/ir.access.csv"]
    menu = ET.fromstring(after["views/x_thing_views.xml"]).find("menuitem")
    assert menu.get("parent") is None and any("menu of its own" in n for n in plan.notes)
    with pytest.raises(EditRefused, match="not a literal"):
        edit.add_model({**files, "__manifest__.py": "dict(name='x')\n"}, ModelSpec("x.other"), "20.0")


# ------------------------------------------------------------ core: add fields
BOOK = """from odoo import fields, models


class LibraryBook(models.Model):
    _name = 'library.book'
    _description = 'Book'

    name = fields.Char(required=True)
    pages = fields.Integer()  # a comment

    def action_read(self):
        return True
"""


def test_fields_go_after_the_last_field_and_compute_methods_at_the_end():
    specs = [FieldSpec("partner_id", "Many2one", comodel="res.partner", label="Author", required=True),
             FieldSpec("line_ids", "One2many", comodel="library.line", inverse="book_id"),
             FieldSpec("tag_ids", "Many2many", comodel="res.partner.category"),
             FieldSpec("state", "Selection", selection=edit.parse_selection("draft:Draft, done")),
             FieldSpec("partner_email", "Char", mode="related", related="partner_id.email"),
             FieldSpec("weight", "Float", mode="computed", depends=("pages",))]
    text = edit.add_fields_to_class(BOOK, "models/library_book.py", "LibraryBook", specs)
    ast.parse(text)
    lines = text.splitlines()
    at = lines.index("    pages = fields.Integer()  # a comment")
    assert lines[at + 1: at + 7] == [
        "    partner_id = fields.Many2one('res.partner', string='Author', required=True)",
        "    line_ids = fields.One2many('library.line', 'book_id')",
        "    tag_ids = fields.Many2many('res.partner.category')",
        "    state = fields.Selection([('draft', 'Draft'), ('done', 'Done')])",
        "    partner_email = fields.Char(related='partner_id.email')",
        "    weight = fields.Float(compute='_compute_weight')"]
    assert lines[0] == "from odoo import api, fields, models"
    assert text.endswith("        return True\n\n    @api.depends('pages')\n    def _compute_weight(self):\n"
                         "        for record in self:\n            record.weight = 0.0\n")
    assert _only_added(BOOK.replace("fields, models", "api, fields, models"), text)
    with pytest.raises(EditRefused, match="already has weight"):
        edit.add_fields_to_class(text, "m.py", "LibraryBook", [FieldSpec("weight", "Float")])


@pytest.mark.parametrize("spec, why", [
    (FieldSpec("Bad", "Char"), "field name"), (FieldSpec("id", "Char"), "keeps"),
    (FieldSpec("x", "Many2one"), "comodel"), (FieldSpec("x_ids", "One2many", comodel="a.b"), "inverse"),
    (FieldSpec("x", "Selection"), "values"), (FieldSpec("x", "Char", mode="related", related="name"), "path"),
    (FieldSpec("x", "Money"), "not one of"),
])
def test_fields_that_cannot_be_written_are_refused(spec: FieldSpec, why: str):
    with pytest.raises(EditRefused, match=why):
        edit.add_fields_to_class(BOOK, "m.py", "LibraryBook", [spec])


def test_classes_that_cannot_be_located_are_refused():
    with pytest.raises(EditRefused, match="no class Other"):
        edit.add_fields_to_class(BOOK, "m.py", "Other", [FieldSpec("x", "Char")])
    one_line = "from odoo import fields, models\nclass A(models.Model): _name = 'a.b'\n"
    with pytest.raises(EditRefused, match="one line"):
        edit.add_fields_to_class(one_line, "m.py", "A", [FieldSpec("x", "Char")])
    shared = BOOK.replace("pages = fields.Integer()  # a comment", "pages = fields.Integer(); x = 1")
    with pytest.raises(EditRefused, match="another statement"):
        edit.add_fields_to_class(shared, "m.py", "LibraryBook", [FieldSpec("y", "Char")])


def test_a_class_without_fields_and_imports():
    text = "class A(models.Model):\n    _inherit = 'res.partner'\n"
    out = edit.add_fields_to_class(text, "m.py", "A", [FieldSpec("x", "Date", mode="computed", depends=("a",))])
    assert out.startswith("from odoo import api, fields\nclass A(models.Model):\n    _inherit = 'res.partner'\n"
                          "\n    x = fields.Date(compute='_compute_x')\n")
    multi = "from odoo import (\n    models,\n)\n\n\nclass A(models.Model):\n    _name = 'a.b'\n"
    out = edit.add_fields_to_class(multi, "m.py", "A", [FieldSpec("x", "Char")])
    assert out.startswith("from odoo import (\n    models,\n)\nfrom odoo import fields\n")  # not rewritten


@pytest.mark.parametrize("series", ["19.0", "20.0"])
def test_fields_are_added_to_the_located_views(series: str):
    files = _module(series)
    specs = [FieldSpec("partner_id", "Many2one", comodel="res.partner"),
             FieldSpec("line_ids", "One2many", comodel="library.line", inverse="book_id")]
    plan = edit.add_fields(files, "models/library_book.py", "LibraryBook", specs)
    assert [c.path for c in plan.changes] == ["models/library_book.py", "views/library_book_views.xml"]
    views = plan.changes[1].after
    root = ET.fromstring(views)
    form = root.find(".//form//group")
    assert [f.get("name") for f in form.findall("field")] == ["name", "active", "partner_id", "line_ids"]
    assert [f.get("name") for f in root.find(".//list").findall("field")] == ["name", "partner_id"]  # no One2many
    assert '                        <field name="partner_id"/>\n' in views  # the anchor's indentation
    again = _apply(files, plan)
    # the same fields again: refused in the class, so nothing at all
    with pytest.raises(EditRefused, match="already has"):
        edit.add_fields(again, "models/library_book.py", "LibraryBook", specs)

    # two form views of the model: none is chosen, and the preview says so
    twice = dict(files)
    twice["views/library_book_views.xml"] = files["views/library_book_views.xml"].replace(
        '<record id="view_library_book_list"', '<record id="view_library_book_form2" model="ir.ui.view">'
        '<field name="model">library.book</field><field name="arch" type="xml"><form><field name="name"/></form>'
        '</field></record>\n    <record id="view_library_book_list"')
    plan = edit.add_fields(twice, "models/library_book.py", "LibraryBook", specs[:1])
    assert [c.path for c in plan.changes] == ["models/library_book.py", "views/library_book_views.xml"]
    assert any("2 form views" in n for n in plan.notes)
    assert ET.fromstring(plan.changes[1].after).find(".//list/field[@name='partner_id']") is not None
    plan = edit.add_fields(files, "models/library_book.py", "LibraryBook", specs[:1], views=False)
    assert [c.path for c in plan.changes] == ["models/library_book.py"]


def test_what_is_written_is_parsed_again():
    with pytest.raises(EditRefused, match="valid Python"):
        edit.validate("models/x.py", "def (:\n")
    with pytest.raises(EditRefused, match="valid XML"):
        edit.validate("views/x.xml", "<odoo><record></odoo>")
    with pytest.raises(EditRefused, match="columns"):
        edit.validate("security/ir.access.csv", "a,b\n1\n")
    with pytest.raises(EditRefused, match="literal"):
        edit.validate("__manifest__.py", "x = 1\n")


# ------------------------------------------------------------ services: apply only what was previewed
def _write(root: Path, files: dict[str, str]) -> Path:
    module = root / "library"
    for path, text in files.items():
        target = module / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())
    return module


def test_apply_writes_the_plan_and_refuses_a_file_changed_since_the_preview(tmp_path: Path):
    module = _write(tmp_path, _module("19.0"))
    files = rad.read_module(module)
    assert "models/library_book.py" in files and rad.module_of(module / "models/library_book.py") == module.resolve()
    plan = edit.add_model(files, ModelSpec("library.author"), "19.0")
    written = rad.apply(module, plan)
    assert sorted(p.relative_to(module.resolve()).as_posix() for p in written) == sorted(c.path for c in plan.changes)
    assert rad.read_module(module) == _apply(files, plan)

    files = rad.read_module(module)
    plan = edit.add_fields(files, "models/library_book.py", "LibraryBook", [FieldSpec("isbn", "Char")])
    (module / "models/library_book.py").write_text(files["models/library_book.py"] + "# by hand\n")
    before = {p: (module / p).read_bytes() for p in files}
    with pytest.raises(rad.StaleFile, match="models/library_book.py"):
        rad.apply(module, plan)
    assert {p: (module / p).read_bytes() for p in files} == before  # not one byte written, not even the views

    files = rad.read_module(module)
    plan = edit.add_model(files, ModelSpec("library.shelf", views=False), "19.0")
    (module / "models/library_shelf.py").write_text("# appeared\n")
    with pytest.raises(rad.StaleFile, match="exists now"):
        rad.apply(module, plan)
    assert (module / "models/library_shelf.py").read_text() == "# appeared\n"
    assert (module / "models/__init__.py").read_text() == files["models/__init__.py"]

    bad = edit.Plan((edit.Change("../outside.py", None, ""),))
    with pytest.raises(rad.RadError, match="inside"):
        rad.apply(module, bad)
    invalid = edit.Plan((edit.Change("models/__init__.py", files["models/__init__.py"], "from . import (\n"),))
    with pytest.raises(rad.RadError, match="valid Python"):
        rad.apply(module, invalid)
    assert (module / "models/__init__.py").read_text() == files["models/__init__.py"]


def test_the_dependencies_models_are_listed(tmp_path: Path):
    module = _write(tmp_path, _module("19.0", depends=("contacts",)))
    other = tmp_path / "contacts" / "models"
    other.mkdir(parents=True)
    (tmp_path / "contacts/__manifest__.py").write_text("{'name': 'c'}\n")
    (other / "partner.py").write_text("from odoo import models\nclass P(models.Model):\n    _name = 'res.partner'\n"
                                      "class Q(models.Model):\n    _inherit = 'res.users'\n")
    assert rad.depends_models(module, []) == ["res.partner"]


# ------------------------------------------------------------ the IDE
@pytest.mark.timeout(90)
async def test_add_model_and_fields_preview_apply_and_refresh_the_editors(tmp_path: Path):
    from textual_vision.constants import Command

    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.dialogs import MessageBox
    from turbodoo.tui.rad import CM_ADD_FIELDS, CM_ADD_MODEL, CM_APPLY, ChangesDialog, FieldsDialog, ModelDialog

    module = _write(tmp_path.resolve(), _module("20.0"))
    app = TurbodooApp(module)

    def dialog_is(kind):
        return lambda: isinstance(getattr(app.screen, "dialog", None), kind) and app.screen.dialog.is_mounted

    async with app.run_test(size=(140, 44)) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the Explorer")
        app.run_command(CM_ADD_MODEL)
        await wait_for(pilot, dialog_is(ModelDialog), what="Add model")
        dialog = app.screen.dialog
        assert Path(dialog.module_line.data).expanduser() == module
        dialog.model_line.data = "library.book"
        dialog.end_modal(Command.OK)
        assert "already exists" in str(dialog.hint.render())  # refused before any preview
        dialog.model_line.data = "library.author"
        dialog.end_modal(Command.OK)
        await wait_for(pilot, dialog_is(ChangesDialog), what="the preview")
        preview = app.screen.dialog
        rows = "\n".join(preview.view.rows_text())
        assert "security/ir.access.csv" in rows and "access_library_author_user" in rows
        assert not (module / "models/library_author.py").exists()  # the preview writes nothing
        preview.end_modal(CM_APPLY)
        await wait_for(pilot, lambda: any(w.path.name == "library_author.py" for w in app.editors()),
                       what="the new model opened")
        assert "from . import library_author" in (module / "models/__init__.py").read_text()

        # Add fields on the open model: its editor shows the new text, saved
        window = app.active_editor()
        assert window.path.name == "library_author.py"
        app.run_command(CM_ADD_FIELDS)
        await wait_for(pilot, dialog_is(FieldsDialog), what="Add fields")
        dialog = app.screen.dialog
        dialog.name_line.data = "partner_id"
        dialog.type.value = 1 << edit.TYPES.index("Many2one")
        dialog.end_modal(Command.OK)
        assert "comodel" in str(dialog.hint.render())
        dialog.comodel_line.data = "res.partner"
        dialog.end_modal(Command.OK)
        await wait_for(pilot, dialog_is(ChangesDialog), what="the fields' preview")
        preview = app.screen.dialog
        assert [c.path for c in preview.plan.changes] == ["models/library_author.py",
                                                          "views/library_author_views.xml"]
        preview.end_modal(CM_APPLY)
        await wait_for(pilot, lambda: "partner_id" in window.editor.text, what="the editor reloaded")
        assert not window.dirty and window.editor.text == (module / "models/library_author.py").read_text()

        # a file changed between the preview and Apply: refused, nothing written
        app.run_command(CM_ADD_FIELDS)
        await wait_for(pilot, dialog_is(FieldsDialog), what="Add fields again")
        app.screen.dialog.name_line.data = "note"
        app.screen.dialog.end_modal(Command.OK)
        await wait_for(pilot, dialog_is(ChangesDialog), what="the third preview")
        views = module / "views/library_author_views.xml"
        views.write_text(views.read_text() + "<!-- by hand -->\n")
        model_before = (module / "models/library_author.py").read_text()
        app.screen.dialog.end_modal(CM_APPLY)
        await wait_for(pilot, dialog_is(MessageBox), what="the refusal")
        assert "Changed since the preview" in "".join(str(w.render()) for w in app.screen.dialog.query("Static"))
        assert (module / "models/library_author.py").read_text() == model_before
        app.screen.dialog.end_modal(Command.OK)
