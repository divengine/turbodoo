# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-011 Add a field to a model of an existing module: the diff first, the files changed only on Apply.

Preconditions: an addons folder with ``library`` (Odoo 19), as File > New Odoo module makes it, with the
model ``library.book``; no settings.
Actions: ``turbodoo ADDONS/library/models/library_book.py``; File > Add fields to model (Alt+F, I);
Name (Alt+N) ``isbn``; Add field (Alt+A); Preview (Enter); Apply (Alt+A).
Expected: the preview shows a diff that adds ``isbn = fields.Char()`` to the model and the field to the
list and form views, and nothing is changed on disk yet; after Apply the model's file has the field after the last one, still parses, keeps every line it
had, and the open editor shows it with no unsaved mark.
"""
import ast

from turbodoo.core.odoo_scaffold import ModuleSpec, module_files
from turbodoo.services.scaffold import generate
from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (140, 44)


async def test_add_a_field_with_a_preview_then_apply(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    generate(box.root, module_files(ModuleSpec(name="library", title="Library", model="library.book",
                                               author="Acceptance tests")))
    model = box.root / "library" / "models" / "library_book.py"
    before = model.read_text(encoding="utf-8")
    app = TurbodooApp(model)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "class LibraryBook")
        await pilot.press("alt+f")
        await until_on_screen(pilot, "Add fields to model...")
        await pilot.press("i")
        await until_on_screen(pilot, "Add field")
        await pilot.press("alt+n", *"isbn", "alt+a")
        await until_on_screen(pilot, "isbn")
        checkpoint.pilot(app, "fields", "File > Add fields to model: isbn, a Char, added to the list")
        await pilot.press("enter")
        await until(pilot, lambda: "Apply writes" in screen(app) and "+     isbn = fields.Char()" in screen(app),
                    "the diff with the new field")
        assert '+                 <field name="isbn"/>' in screen(app)  # and in the list view
        assert model.read_text(encoding="utf-8") == before, "the preview changed the file"
        checkpoint.pilot(app, "diff", "The changes as a unified diff; nothing is written yet")
        await pilot.press("alt+a")
        await until(pilot, lambda: "isbn = fields.Char(" in model.read_text(encoding="utf-8"), "the field on disk")
        await until(pilot, lambda: "isbn = fields.Char(" in screen(app), "the editor showing the field")
        checkpoint.pilot(app, "applied", "Applied: the model's file has the field, and the editor shows it")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit (nothing unsaved)")

    after = model.read_text(encoding="utf-8")
    ast.parse(after)
    assert all(line in after.splitlines() for line in before.splitlines())  # only added lines
    assert after.index("isbn = fields.Char(") > after.index("active = fields.Boolean(")
    views = (box.root / "library" / "views" / "library_book_views.xml").read_text(encoding="utf-8")
    assert views.count('<field name="isbn"/>') == 2  # the list and the form
