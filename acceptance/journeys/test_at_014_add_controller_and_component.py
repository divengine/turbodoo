# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-014 Add a controller and an OWL client action to a module: the diff first, the files written only on Apply.

Preconditions: an addons folder with ``library`` (Odoo 19), as File > New Odoo module makes it, with the
model ``library.book``; no settings.
Actions: ``turbodoo ADDONS/library/models/library_book.py``; File > Add controller (Alt+F, T); the route
offered (``/library/hello``); Preview (Enter); Apply (Alt+A). File > Add OWL component (Alt+F, W); Name
(Alt+N) ``book_dashboard``; Options (Alt+O), Client action (A); Preview (Enter); Apply (Alt+A).
Expected: each preview shows the diff (the route and ``from . import controllers``; the component, its
``ir.actions.client``, menu and the manifest's ``assets``) while nothing is on disk yet; after each Apply the
files are written and parse (Python, XML, the manifest as a literal), the module's ``__init__.py`` keeps its
line and imports the controllers, and the new controller, then the component's script, is open in front.
"""
import ast
import xml.etree.ElementTree as ET

from turbodoo.core.odoo_scaffold import ModuleSpec, module_files
from turbodoo.services.scaffold import generate
from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (140, 44)


async def test_add_a_controller_and_a_component_with_a_preview_then_apply(box, monkeypatch, evidence, checkpoint,
                                                                          no_process_left):
    box.apply(monkeypatch)
    generate(box.root, module_files(ModuleSpec(name="library", title="Library", model="library.book",
                                               author="Acceptance tests")))
    module = box.root / "library"
    model = module / "models" / "library_book.py"
    manifest_before = (module / "__manifest__.py").read_text(encoding="utf-8")
    app = TurbodooApp(model)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "class LibraryBook")
        await pilot.press("alt+f")
        await until_on_screen(pilot, "Add controller...")
        await pilot.press("t")
        await until_on_screen(pilot, "/library/hello")
        checkpoint.pilot(app, "controller", "File > Add controller: the module and the route offered")
        await pilot.press("enter")
        await until(pilot, lambda: "Apply writes" in screen(app) and "+ from . import controllers" in screen(app),
                    "the controller's diff")
        assert "@http.route('/library/hello', type='http', auth='user')" in screen(app)
        assert not (module / "controllers").exists(), "the preview wrote files"
        checkpoint.pilot(app, "controller-diff", "The controller as a diff; nothing is written yet")
        await pilot.press("alt+a")
        await until(pilot, lambda: (module / "controllers" / "main.py").is_file(), "the controller on disk")
        await until(pilot, lambda: "class LibraryController(http.Controller):" in screen(app),
                    "the controller open in front")

        await pilot.press("alt+f")
        await until_on_screen(pilot, "Add OWL component...")
        await pilot.press("w")
        await until_on_screen(pilot, "Assets bundle")
        await pilot.press("alt+n", *"book_dashboard", "alt+o", "a")
        checkpoint.pilot(app, "component", "File > Add OWL component: book_dashboard, a client action")
        await pilot.press("enter")
        added = "+         'views/book_dashboard_action.xml',"
        await until(pilot, lambda: "Apply writes" in screen(app) and added in screen(app), "the component's diff")
        assert "'web.assets_backend': [" in screen(app)
        assert (module / "__manifest__.py").read_text(encoding="utf-8") == manifest_before, "the preview wrote"
        checkpoint.pilot(app, "component-diff", "The component, its action, menu and assets as a diff")
        await pilot.press("alt+a")
        script = module / "static" / "src" / "book_dashboard" / "book_dashboard.js"
        await until(pilot, script.is_file, "the component on disk")
        await until(pilot, lambda: 'registry.category("actions").add(' in screen(app), "the script open in front")
        checkpoint.pilot(app, "applied", "Applied: the component's script is open")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit (nothing unsaved)")

    assert (module / "__init__.py").read_text(encoding="utf-8") == "from . import models\nfrom . import controllers\n"
    assert (module / "controllers" / "__init__.py").read_text(encoding="utf-8") == "from . import main\n"
    ast.parse((module / "controllers" / "main.py").read_text(encoding="utf-8"))
    manifest = ast.literal_eval((module / "__manifest__.py").read_text(encoding="utf-8"))
    assert manifest["assets"] == {"web.assets_backend": ["library/static/src/book_dashboard/book_dashboard.js",
                                                         "library/static/src/book_dashboard/book_dashboard.xml"]}
    assert "views/book_dashboard_action.xml" in manifest["data"]
    template = ET.parse(module / "static" / "src" / "book_dashboard" / "book_dashboard.xml").getroot()
    assert template[0].get("t-name") == "library.BookDashboard"
    action = ET.parse(module / "views" / "book_dashboard_action.xml").getroot()
    assert action.find("record").get("model") == "ir.actions.client"
