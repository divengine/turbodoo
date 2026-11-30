# SPDX-License-Identifier: GPL-3.0-or-later
"""The static model explorer (#18): model classes and fields read with ``ast``, definitions and extensions
resolved across addons in load order, what cannot be resolved kept explicit, bounded neighbourhoods, the
CLI's ``turbodoo models`` and Window > Odoo models, from the module list to a field's source line."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from helpers import wait_for
from test_addons import write
from turbodoo.cli.main import main
from turbodoo.core.models import ModelIndex, Why, declarations, model_lines, relation_lines
from turbodoo.services.models import ModelBounds, scan_models

BOOK = '''from odoo import api, fields, models

NAME = 'library.dynamic'


class LibraryBook(models.Model):
    _name = 'library.book'
    _description = 'Book'
    _inherit = ['mail.thread']

    name = fields.Char('Title', required=True)
    author_id = fields.Many2one('library.author', string='Author')
    tag_ids = fields.Many2many('library.tag')
    loan_ids = fields.One2many('library.loan', 'book_id', 'Loans')
    author_name = fields.Char(related='author_id.name')
    count = fields.Integer(compute='_compute_count', inverse='_inverse_count')
    publisher_id = fields.Many2one(comodel_name='res.partner')

    def _compute_count(self):
        pass


class LibraryAuthor(models.Model):
    _name = _description = 'library.author'
    _inherits = {'res.partner': 'partner_id'}

    partner_id = fields.Many2one('res.partner', required=True, ondelete='cascade', delegate=True)
    book_ids = fields.One2many('library.book', 'author_id')


class LibraryLoan(models.TransientModel):
    _name = 'library.loan'
    _description = 'Loan'

    book_id = fields.Many2one('library.book')


class Dynamic(models.Model):
    _name = NAME


class NotAModel:
    _name = 'not.a.model'
'''

MAIL = '''from odoo import fields, models


class MailThread(models.AbstractModel):
    _name = 'mail.thread'
    _description = 'Discussion'

    message_ids = fields.One2many('mail.message', 'res_id')
    message_count = fields.Integer(compute=lambda self: None)


class MailMessage(models.Model):
    _name = 'mail.message'

    res_id = fields.Integer()
'''

EXTRA = '''from odoo import fields, models
from odoo.addons.library.models.book import LibraryBook


class Book(models.Model):
    _inherit = 'library.book'

    name = fields.Char('Name')
    isbn = fields.Char()


class Partner(models.Model):
    _inherit = 'res.partner'

    book_ids = fields.One2many('library.book', 'publisher_id')


class SubBook(LibraryBook):
    _name = 'library.book.copy'
'''


def models_fixture(root: Path) -> Path:
    return write(root, {
        "library/__manifest__.py": "{'name': 'Library', 'depends': ['mail']}",
        "library/__init__.py": "from . import models\n",
        "library/models/__init__.py": "from . import book\n",
        "library/models/book.py": BOOK,
        "library/tests/test_book.py": "from odoo import models\nclass T(models.Model):\n    _name = 'x.test'\n",
        "mail/__manifest__.py": "{'name': 'Mail'}",
        "mail/__init__.py": "",
        "mail/models/mail_thread.py": MAIL,
        "library_extra/__manifest__.py": "{'name': 'Extra', 'depends': ['library']}",
        "library_extra/__init__.py": "",
        "library_extra/models/book.py": EXTRA,
        "library_extra/models/broken.py": "class _name(:\n",
    })


def test_a_file_s_model_classes_and_fields():
    decls, error = declarations(BOOK, "library", "library/models/book.py")
    assert error is None
    assert [(d.class_name, d.kind, d.name, d.defines) for d in decls] == [
        ("LibraryBook", "model", "library.book", True), ("LibraryAuthor", "model", "library.author", True),
        ("LibraryLoan", "transient", "library.loan", True), ("Dynamic", "model", None, False)]
    book, author = decls[0], decls[1]
    assert book.description == "Book" and book.parents == ("mail.thread",) and (book.line, book.column) == (6, 6)
    fields = {f.name: f for f in book.fields}
    assert fields["name"].string == "Title" and fields["name"].type == "Char" and fields["name"].line == 11
    assert fields["name"].column == 4
    assert (fields["author_id"].comodel, fields["author_id"].string) == ("library.author", "Author")
    assert (fields["loan_ids"].comodel, fields["loan_ids"].inverse_name, fields["loan_ids"].string) == (
        "library.loan", "book_id", "Loans")
    assert fields["author_name"].related == "author_id.name"
    assert (fields["count"].compute, fields["count"].inverse) == ("_compute_count", "_inverse_count")
    assert fields["publisher_id"].comodel == "res.partner"
    assert author.description == "library.author" and author.inherits == (("res.partner", "partner_id"),)
    assert author.fields[0].delegate
    assert decls[3].dynamic == ("_name",)
    assert declarations("class (", "m", "m/x.py")[1].startswith("m/x.py:1")


def test_the_index_resolves_definitions_extensions_and_keeps_doubts(tmp_path: Path):
    found = scan_models(models_fixture(tmp_path / "addons"))
    index = found.index
    assert found.files_read == 8 and found.files_parsed == 4  # tests are not read; files without _name, not parsed
    assert index.modules == ["mail", "library", "library_extra"]  # the load order
    assert sorted(index.models) == ["library.author", "library.book", "library.book.copy", "library.loan",
                                    "mail.message", "mail.thread", "res.partner"]
    book = index.get("library.book")
    assert book.definition.module == "library" and [d.module for d in book.extensions] == ["library_extra"]
    assert book.kind == "model" and book.description == "Book" and book.parents == ("mail.thread",)
    fields = {e.field.name: e for e in book.fields()}
    assert fields["name"].decl.module == "library_extra" and fields["name"].field.string == "Name"  # the last
    assert fields["isbn"].decl.module == "library_extra"
    assert [p for p, _e in index.inherited_fields("library.book")] == ["mail.thread", "mail.thread"]
    assert index.get("library.loan").kind == "transient" and index.get("mail.thread").kind == "abstract"
    copy = index.get("library.book.copy")  # a Python subclass of an imported model class
    assert copy.definition is not None and copy.definition.module == "library_extra"
    assert not index.get("res.partner").defined
    doubts = {(u.why, u.name) for u in index.unresolved}
    assert (Why.UNDEFINED_MODEL, "res.partner") in doubts
    assert (Why.UNDEFINED_COMODEL, "library.tag") in doubts and (Why.UNDEFINED_COMODEL, "res.partner") in doubts
    assert (Why.UNDEFINED_DELEGATE, "res.partner") in doubts and (Why.DYNAMIC, "Dynamic") in doubts
    assert "not.a.model" not in index.models and "x.test" not in index.models
    assert len(index.errors) == 1 and index.errors[0].startswith("library_extra/models/broken.py:1")
    by_module = index.by_module()
    assert list(by_module) == ["library", "library_extra", "mail"]
    assert [m.name for m in by_module["library_extra"][1]] == ["library.book", "res.partner"]
    assert found.source("library/models/book.py") == (tmp_path / "addons/library/models/book.py").absolute()
    small = scan_models(tmp_path / "addons", bounds=ModelBounds(max_files=1))
    assert small.index.truncated and small.files_read == 1


def test_neighbourhoods_are_bounded(tmp_path: Path):
    index = scan_models(models_fixture(tmp_path / "addons")).index
    one = index.neighbourhood("library.book", depth=1)
    assert one.nodes == ("library.book", "mail.thread", "library.author", "library.loan", "res.partner",
                         "library.tag")
    assert {(e.label, e.kind) for e in one.edges} >= {("_inherit", "inherit"), ("author_id", "many2one"),
                                                      ("loan_ids", "one2many"), ("tag_ids", "many2many")}
    assert set(one.undefined) == {"res.partner", "library.tag"}
    two = index.neighbourhood("library.book", depth=2)
    assert "mail.message" in two.nodes and not two.truncated
    assert index.neighbourhood("library.book", depth=5).depth == 2
    tight = index.neighbourhood("library.book", depth=2, max_nodes=3)
    assert tight.truncated and len(tight.nodes) == 3
    incoming = index.neighbourhood("library.book", incoming=True)
    assert {(e.source, e.label) for e in incoming.edges if e.incoming} == {
        ("library.author", "book_ids"), ("library.loan", "book_id"), ("res.partner", "book_ids")}
    lines = relation_lines(index, two)
    assert lines[0] == "library.book [model, library]  Book"
    assert "├─ author_id → library.author  [many2one]" in lines
    assert any(line.startswith("│  ") and "book_ids → library.book  [one2many]" in line for line in lines)
    assert "└─ tag_ids → library.tag  [many2many] (not defined here)" in lines
    text = "\n".join(model_lines(index, "library.book", 1))
    assert "defined in library at library/models/book.py:6" in text and "library_extra" in text
    assert isinstance(ModelIndex.build([]), ModelIndex)


def test_the_cli_lists_models_and_shows_one(tmp_path: Path, monkeypatch):
    root = models_fixture(tmp_path / "addons")
    out, err = io.StringIO(), io.StringIO()
    assert main(["models", str(root)], out=out, err=err) == 0
    text = out.getvalue()
    assert "library:" in text and "library.book" in text and "6 models defined, 1 only extended" in text
    out = io.StringIO()
    assert main(["models", str(root), "library.book", "--depth", "2", "--incoming"], out=out) == 0
    assert "← res.partner.book_ids" in out.getvalue()
    out = io.StringIO()
    assert main(["models", str(root), "library.book", "--json"], out=out) == 0
    data = json.loads(out.getvalue())
    assert data["definition"] == "library/models/book.py:6" and data["relations"]["center"] == "library.book"
    assert [f["name"] for f in data["fields"]][:2] == ["author_id", "author_name"]
    out = io.StringIO()
    assert main(["models", str(root), "--json"], out=out) == 0 and json.loads(out.getvalue())["schema"] == 1
    assert main(["models", str(root), "no.such"], out=io.StringIO(), err=err) == 1
    monkeypatch.chdir(root)
    out = io.StringIO()
    assert main(["models", "library.loan"], out=out) == 0 and out.getvalue().startswith("library.loan [transient")
    assert main(["models", str(tmp_path / "nowhere")], out=io.StringIO(), err=err) == 2


@pytest.mark.timeout(60)
async def test_the_models_window_goes_from_modules_to_a_field_s_source(tmp_path: Path):
    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.models import CM_MODELS, ModelsWindow

    root = models_fixture(tmp_path / "addons").resolve()
    app = TurbodooApp(root)
    async with app.run_test(size=(140, 44)) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the Explorer")
        app.run_command(CM_MODELS)
        await wait_for(pilot, lambda: app.models_window() is not None and app.models_window().index is not None,
                       what="the models read")
        window: ModelsWindow = app.models_window()
        tree = window.models_tree
        await wait_for(pilot, lambda: app.active_window() is window, what="the window in front")
        assert window.title == "Models: addons"
        assert [line.split("  ")[0] for line in window.lines[:3]] == ["library", "library_extra", "mail"]
        assert "6 models, 1 only extended" in window.lines[-1]
        module = next(n for n in tree.root.children if n.data.text == "library")
        module.expand()
        book = next(n for n in module.children if n.data.model == "library.book")
        book.expand()
        await wait_for(pilot, lambda: book.data.loaded, what="the model unfolded")
        groups = {str(n.label).split(" (")[0]: n for n in book.children}
        assert {"Fields", "From parents", "Extended by", "Relations", "Referenced by", "Unresolved"} <= set(groups)
        assert [str(n.label) for n in groups["Extended by"].children] == [
            "library_extra  library_extra/models/book.py:5"]
        relation = next(n for n in groups["Relations"].children if n.data.name == "author_id")
        assert str(relation.label) == "author_id → library.author  [many2one]" and relation.allow_expand
        relation.expand()
        await wait_for(pilot, lambda: relation.data.loaded, what="depth 2")
        second = [n for n in relation.children]
        assert any(n.data.name == "book_ids" and not n.allow_expand for n in second)  # depth 2: no further
        # the filter keeps the modules that hold a match
        tree.set_filter("loan")
        await pilot.pause()
        assert any("library.loan" in line for line in window.lines)
        tree.set_filter("")
        # Enter on a field: its file, at its line
        groups["Fields"].expand()
        field = next(n for n in groups["Fields"].children if n.data.name == "isbn")
        await pilot.pause()
        tree.move_cursor(field)
        tree.action_select_cursor()
        await wait_for(pilot, lambda: app.active_editor() is not None
                       and app.active_editor().path == root / "library_extra/models/book.py", what="the source")
        editor = app.active_editor().editor
        await wait_for(pilot, lambda: editor.cursor_location[0] == 8, what="the field's line")
        assert editor.selected_text == "isbn"


@pytest.mark.timeout(120)
def test_processes_parse_a_large_folder_to_the_same_index(tmp_path: Path):
    root = models_fixture(tmp_path / "addons")
    alone = scan_models(root, bounds=ModelBounds(processes=1)).index
    shared = scan_models(root, bounds=ModelBounds(processes=2, parallel_from=1)).index
    assert json.dumps(shared.to_dict()) == json.dumps(alone.to_dict())
