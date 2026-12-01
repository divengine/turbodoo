# SPDX-License-Identifier: GPL-3.0-or-later
"""AT-052 Window > Odoo models compared with an instance through its JSON-2 route, the secret typed once.

Preconditions: a fake JSON-2 server on 127.0.0.1 (tests/fake_odoo.py: Odoo 19, ``res.partner``,
``res.users``, ``ir.model``); a folder with the addon ``acme`` (``acme.thing``, and ``res.partner``
extended with ``x_level``) and a workspace whose instance ``dev`` has a JSON-2 route with the ``session``
provider; no other settings.
Actions: ``turbodoo FOLDER``; Window > Odoo models (Alt+W, M); Ctrl+E; Down (``dev``: compared with the
folder); Enter; type the key; Enter; End, Up x3 (``res.partner``); Right; Right, Down, Right (its fields);
Ctrl+R; Alt+X.
Expected: the secret is asked once; ``acme.thing`` is marked only in the source and the instance's other
models are listed apart; unfolded, ``res.partner``'s fields are read then and ``x_level`` is marked only in
the source; Ctrl+R reads everything again without asking; the key is on no screen and in no file.
"""
from fake_odoo import KEY, FakeOdoo

from support.pilot import screen, until, until_on_screen
from turbodoo.tui.app import TurbodooApp

SIZE = (150, 44)
PARTNER = '''from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    x_level = fields.Integer()


class AcmeThing(models.Model):
    _name = "acme.thing"
    _description = "Thing"
'''
SETTINGS = '''{"schema": 1, "instances": {"dev": {"database": "acme", "routes": [
  {"name": "api", "kind": "json2", "url": "%s", "credential": {"provider": "session", "account": "admin"}}]}}}
'''


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


async def test_models_compared_with_an_instance(box, monkeypatch, evidence, checkpoint, no_process_left):
    box.apply(monkeypatch)
    server = FakeOdoo()
    try:
        await scenario(box, server, checkpoint)
    finally:
        server.close()
    keyed = [r for r in server.requests if r["method"] == "POST"]
    assert keyed and all(r["headers"]["Authorization"] == f"bearer {KEY}" for r in keyed)
    for path in box.root.rglob("*"):
        if path.is_file():
            assert KEY not in path.read_text(encoding="utf-8", errors="replace"), path
    for path in box.home.rglob("*"):
        if path.is_file():
            assert KEY not in path.read_text(encoding="utf-8", errors="replace"), path


async def scenario(box, server, checkpoint):
    write(box.root, {".turbodoo/settings.json": SETTINGS % server.url,
                     "acme/__manifest__.py": "{'name': 'Acme', 'depends': ['base']}\n",
                     "acme/__init__.py": "from . import models\n",
                     "acme/models/__init__.py": "from . import partner\n",
                     "acme/models/partner.py": PARTNER})
    app = TurbodooApp(box.root)
    asked = []
    async with app.run_test(size=SIZE) as pilot:
        await until_on_screen(pilot, "type to filter")
        await pilot.press("alt+w")
        await until_on_screen(pilot, "Odoo models")
        await pilot.press("m")
        await until(pilot, lambda: "acme.thing" in screen(app) and "Models:" in screen(app), "the folder's models")
        assert not server.requests  # the folder alone: no instance is asked
        await pilot.press("ctrl+e")
        await until_on_screen(pilot, "dev: compared with the folder")
        checkpoint.pilot(app, "source", "Ctrl+E: the folder, or the instance dev alone or compared")
        await pilot.press("down", "enter")
        await until_on_screen(pilot, "API key or password")
        asked.append(1)
        checkpoint.pilot(app, "secret", "The session provider asks the route's secret")
        await pilot.press(*KEY)
        await pilot.press("enter")
        await until(pilot, lambda: "Instance dev:" in screen(app), "the comparison")
        text = screen(app)
        assert "acme.thing  Thing  [only in the source" in text and "Only in the instance: 2 models" in text
        checkpoint.pilot(app, "compared", "acme.thing only in the source; the instance's other models apart")
        await pilot.press("home", "down", "down")  # acme, acme.thing, res.partner
        await until(pilot, lambda: app.models_window().models_tree.cursor_node is not None and str(
            app.models_window().models_tree.cursor_node.label).startswith("res.partner"), "res.partner")
        await pilot.press("right")
        await until_on_screen(pilot, "Only in the instance (2)")
        await pilot.press("right", "down", "right")  # onto its first row, then Fields, unfolded
        await until(pilot, lambda: "x_level: Integer  [acme]  [only in the source" in screen(app), "the fields")
        checkpoint.pilot(app, "fields", "res.partner's fields: x_level only in the source")
        reads = len(server.requests)
        await pilot.press("ctrl+r")
        await until(pilot, lambda: len(server.requests) > reads and "Instance dev:" in screen(app), "read again")
        assert "API key or password" not in screen(app)  # asked once: the session keeps it for the run
        assert KEY not in screen(app)
        await pilot.press("alt+x")
        await until(pilot, lambda: not app.is_running, "Turbodoo to exit")
    assert asked == [1]
