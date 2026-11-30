# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-010 File > New Odoo module: the wizard, the preview, the module written and opened.

Preconditions: an empty addons folder; no settings.
Actions: ``turbodoo ADDONS``; Alt+F, M (New Odoo module); type the technical name ``library``,
the display name ``Library``, the author and the first model ``library.book``; Enter (Preview); in
the preview, Alt+G (Generate).
Expected: nothing is on disk while the preview shows; after Generate the module's manifest, model,
access rights (Odoo 19's ``ir.model.access.csv``) and views are on disk and are what Odoo expects
(the manifest is a literal, the Python and the XML parse); the model's file is open in front, editable.
"""
import ast
import xml.etree.ElementTree as ET

from turbodoo.tui.app import TurbodooApp

from support.pilot import until, until_on_screen

SIZE = (140, 44)


async def test_new_module_wizard_previews_then_writes(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    module = box.root / "library"
    app = TurbodooApp(box.root)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "type to filter")  # the Explorer
        await pilot.press("alt+f")
        await until_on_screen(pilot, "New Odoo module...")
        await pilot.press("m")
        await until_on_screen(pilot, "Technical name")
        await pilot.press("alt+t", *"library", "alt+d", *"Library", "alt+h", *"Acceptance tests",
                          "alt+m", *"library.book")
        await until_on_screen(pilot, "library.book")
        checkpoint.pilot(app, "wizard", "File > New Odoo module, filled in")
        await pilot.press("enter")
        await until_on_screen(pilot, "new files in")
        assert not module.exists(), "the preview wrote something"
        checkpoint.pilot(app, "preview", "The preview lists every file; nothing is on disk yet")
        await pilot.press("alt+g")
        await until(pilot, lambda: (module / "models" / "library_book.py").is_file(), "the module on disk")
        await until_on_screen(pilot, "library_book.py")
        checkpoint.pilot(app, "generated", "The module is written; its model is open in front")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit after Alt+X")

    manifest = ast.literal_eval((module / "__manifest__.py").read_text(encoding="utf-8"))
    assert manifest["name"] == "Library" and manifest["version"].startswith("19.0.")
    assert manifest["data"] == ["security/ir.model.access.csv", "views/library_book_views.xml"]
    ast.parse((module / "models" / "library_book.py").read_text(encoding="utf-8"))
    ET.parse(module / "views" / "library_book_views.xml")
    assert "model_library_book" in (module / "security" / "ir.model.access.csv").read_text(encoding="utf-8")
