# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-031 Odoo frontend files: the Outline of an XML view and F12 from its ``inherit_id`` to the view it extends.

Preconditions: ``tests/fixtures/addons`` (``library_web``, and ``library_web_extra``, which extends its form
view and its QWeb template); no settings.
Actions: ``turbodoo ADDONS/library_web_extra/views/library_book_views.xml``; Ctrl+F
``library_web.view_library_book_form``, Enter; F12; Alt+Left.
Expected: the Outline lists the view and what it inherits; F12 opens ``library_web``'s views with the
record ``view_library_book_form``, in another window; Alt+Left comes back to the extension.
"""
from turbodoo.tui.app import TurbodooApp

from support.isolation import copy_fixture
from support.pilot import screen, until, until_on_screen

SIZE = (150, 44)


async def test_outline_and_f12_from_inherit_id(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    addons = copy_fixture(box, "addons")
    extra = addons / "library_web_extra" / "views" / "library_book_views.xml"
    app = TurbodooApp(extra)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "V view_library_book_form_ex")  # the Outline (its line is cut at its width)
        checkpoint.pilot(app, "outline", "The Outline of an XML view that inherits another module's view")
        await pilot.press("ctrl+f")
        await until_on_screen(pilot, "Text to find")
        await pilot.press(*"library_web.view_library_book_form", "enter")
        await until(pilot, lambda: "Text to find" not in screen(app), "the match selected")
        await pilot.press("f12")
        await until(pilot, lambda: 'record id="view_library_book_form"' in screen(app)
                    and "library_web/views/library_book_views.xml" in screen(app), "the inherited view")
        checkpoint.pilot(app, "definition", "F12 opened the view it inherits, in library_web")
        await pilot.press("alt+left")
        await until(pilot, lambda: "library_web_extra/views/library_book_views.xml" in screen(app).splitlines()[1]
                    or 'ref="library_web.view_library_book_form"' in screen(app), "back to the extension")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit")
