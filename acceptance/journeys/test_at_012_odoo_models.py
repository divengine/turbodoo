# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-012 Window > Odoo models: the modules, a model's fields and relations, and a field's source.

Preconditions: an addons folder with ``library`` (``library.book`` with a Many2one to ``library.author``)
and ``library_extra``, which extends ``library.book``; no settings.
Actions: ``turbodoo ADDONS``; Window > Odoo models (Alt+W, M); type ``book`` (the filter); Home, Down
(``library.book`` in ``library``); Right (unfold); Enter.
Expected: the window lists the modules with the models they define (M) and extend (E), and the filter keeps
the matches; unfolded, ``library.book`` shows its fields, its extender and its relations; Enter opens
``library/models/book.py`` at the model's class.
"""
from turbodoo.tui.app import TurbodooApp

from support.pilot import screen, until, until_on_screen

SIZE = (150, 44)
BOOK = '''from odoo import fields, models


class LibraryBook(models.Model):
    _name = "library.book"
    _description = "Book"

    name = fields.Char("Title", required=True)
    author_id = fields.Many2one("library.author", string="Author")


class LibraryAuthor(models.Model):
    _name = "library.author"
    _description = "Author"

    name = fields.Char()
    book_ids = fields.One2many("library.book", "author_id")
'''
EXTRA = '''from odoo import fields, models


class LibraryBook(models.Model):
    _inherit = "library.book"

    isbn = fields.Char()
'''


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


async def test_models_window_to_a_fields_source(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    write(box.root, {"library/__manifest__.py": "{'name': 'Library', 'depends': ['base']}\n",
                     "library/__init__.py": "from . import models\n",
                     "library/models/__init__.py": "from . import book\n",
                     "library/models/book.py": BOOK,
                     "library_extra/__manifest__.py": "{'name': 'Extra', 'depends': ['library']}\n",
                     "library_extra/__init__.py": "from . import models\n",
                     "library_extra/models/__init__.py": "from . import book\n",
                     "library_extra/models/book.py": EXTRA})
    app = TurbodooApp(box.root)
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "type to filter")
        await pilot.press("alt+w")
        await until_on_screen(pilot, "Odoo models")
        await pilot.press("m")
        await until(pilot, lambda: "library_extra" in screen(app) and "Models:" in screen(app), "the models read")
        checkpoint.pilot(app, "modules", "Window > Odoo models: the modules and the models they define or extend")
        await pilot.press(*"book")
        await until_on_screen(pilot, "library.book")
        await pilot.press("home", "down", "right")  # the first module, its model, unfolded
        await until(pilot, lambda: "Extended by (1)" in screen(app) and "Fields (" in screen(app), "the model unfolded")
        checkpoint.pilot(app, "unfolded", "library.book unfolded: its fields, its extender and its relations")
        await pilot.press("enter")
        await until(pilot, lambda: "library/models/book.py" in screen(app) and "class LibraryBook" in screen(app),
                    "the model's source")
        checkpoint.pilot(app, "source", "Enter opened the model's source")
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit")
