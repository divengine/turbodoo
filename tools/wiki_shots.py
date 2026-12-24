# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, tools/wiki_shots.py (rasterise, save, settle, until, main), dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's app and its own shots, on a synthetic demo set of Odoo addons built in a temporary folder.
"""Screenshots of the wiki manual, taken from the real app on a demo folder of Odoo addons.

    .venv/bin/python tools/wiki_shots.py --out ../turbodoo.wiki/images [shot ...]

Each shot drives Turbodoo with Textual's Pilot, exports an SVG and converts it to PNG with rsvg-convert.
The demo addons are synthetic (``demo_folder``: a generated ``library`` module with more fields, the
frontend addons of ``tests/fixtures/addons``; for some shots a ``library_member`` addon or a
``turbodoo_debug_demo`` addon with a controller), made in a temporary folder under /tmp (or
``TURBODOO_SHOTS_TMP``, such as /var/tmp), with Git commits of a demo author on fixed dates and a
Git configuration of the run's own: nothing of the user's is shown or changed. Every picture is checked
before it is written: one that shows the home folder, a ``~/`` path, the user's name or Git identity, or
where Odoo really lives stops the run.

The language server and debugger shots need the ``[python]`` extra (basedpyright, debugpy). The shots of
Odoo's own code and server (``python_intelligence``, ``debug_odoo``; ``completion`` uses it when there is
one) need an Odoo Community checkout (``TURBODOO_SHOTS_ODOO``) and a Python with Odoo's requirements
(``TURBODOO_SHOTS_ODOO_PYTHON``), both only read: the demo reaches them through links and a virtual
environment of its own inside the temporary folder, so the pictures show the demo's paths. ``debug_odoo``,
``odoo_shell`` and ``shell_assist`` also need PostgreSQL's ``initdb`` and ``pg_ctl`` (on the PATH, in /usr/lib/postgresql/*/bin, or
``TURBODOO_SHOTS_PG_BIN``): each runs a throwaway PostgreSQL of its own, on a socket in the temporary folder,
and never connects to another server. Made on Linux (on Windows the temporary folder is in the profile).

Needs rsvg-convert (librsvg) and the Liberation Mono font. Two fixes are applied to the SVG so that it
rasterises like the terminal: Liberation Mono advances 12.0px per cell where Textual lays out 12.2px,
hence letter-spacing 0.2px; and librsvg drops a text span's leading no-break space, hence plain spaces
with xml:space="preserve".
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
SIZE = (130, 38)
PALETTE = "turbo-pascal"
OUT: Path = Path()
SVG_DIR: Path = Path()

BOOK = '''from odoo import api, fields, models


class LibraryBook(models.Model):
    _name = 'library.book'
    _description = 'Book'

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    isbn = fields.Char(string='ISBN')
    pages = fields.Integer()
    author_id = fields.Many2one('library.author', string='Author')
    tag_ids = fields.Many2many('library.tag', string='Tags')
    summary = fields.Char(compute='_compute_summary')

    @api.depends('name', 'pages')
    def _compute_summary(self):
        for book in self:
            book.summary = f"{book.name} ({book.pages} pages)"


class LibraryAuthor(models.Model):
    _name = 'library.author'
    _description = 'Author'

    name = fields.Char(required=True)
    book_ids = fields.One2many('library.book', 'author_id', string='Books')


class LibraryTag(models.Model):
    _name = 'library.tag'
    _description = 'Tag'

    name = fields.Char(required=True)
'''
INVOICE = '''import sys


def subtotal(quantity, price):
    amount = quantity * price
    return amount


def total(lines):
    result = 0
    for quantity, price in lines:
        result += subtotal(quantity, price)
    return result


print("total", total([(2, 10), (3, 5)]))
print("done", file=sys.stderr)
'''
MEMBER = """from odoo import api, fields, models
from odoo.exceptions import ValidationError


class LibraryMember(models.Model):
    _name = "library.member"
    _description = "Library member"
    _inherit = ["mail.thread"]

    name = fields.Char(required=True)
    partner_id = fields.Many2one("res.partner", string="Contact")
    card_number = fields.Char()
    active = fields.Boolean(default=True)
    borrowed_count = fields.Integer(compute="_compute_borrowed_count")
    card_since = fields.Date(string="Member since")

    @api.depends("card_number")
    def _compute_borrowed_count(self):
        for member in self:
            member.borrowed_count = len(member.card_number or "")


    @api.constrains("card_number")
    def _check_card_number(self):
        for member in self:
            if member.card_number and not member.card_number.isdigit():
                raise ValidationError("The card number has digits only.")
"""
MEMBER_ADDON = {
    "__manifest__.py": "{\n    'name': 'Library members',\n    'version': '19.0.1.0.0',\n"
                       "    'depends': ['base', 'mail'],\n    'author': 'Turbodoo demo',\n"
                       "    'license': 'LGPL-3',\n}\n",
    "__init__.py": "from . import models\n",
    "models/__init__.py": "from . import library_member\n",
    "models/library_member.py": MEMBER,
}
DEBUG_ADDON = {
    "__manifest__.py": "{\n    'name': 'Turbodoo debug demo',\n    'version': '19.0.1.0.0',\n"
                       "    'depends': ['base'],\n    'author': 'Turbodoo demo',\n    'license': 'LGPL-3',\n}\n",
    "__init__.py": "from . import controllers\n",
    "controllers/__init__.py": "from . import main\n",
    "controllers/main.py": """from odoo import http
from odoo.http import request


class DebugDemo(http.Controller):

    @http.route("/turbodoo/partners", type="http", auth="public")
    def partners(self):
        partners = request.env["res.partner"].sudo().search([], limit=5)
        names = [partner.display_name for partner in partners]
        summary = f"{len(names)} partners: " + ", ".join(names)
        return request.make_response(summary, headers=[("Content-Type", "text/plain")])
""",
}
PARTNER = """from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    borrowed_book_ids = fields.One2many("library.book", "borrower_id")
    borrowed_count = fields.Integer(compute="_compute_borrowed_count")

    def _compute_borrowed_count(self):
        for partner in self:
            partner.borrowed_count = len(partner.borrowed_book_ids)
"""


def demo_folder(base: Path) -> Path:
    """The demo addons: a ``library`` module as File > New Odoo module makes it, with more fields and models,
    the frontend addons of the test fixtures, and a small script to debug. Returns the addons folder."""
    from turbodoo.core.odoo_scaffold import ModuleSpec, module_files
    from turbodoo.services.scaffold import generate

    addons = base / "odoo-addons"
    addons.mkdir(parents=True)
    generate(addons, module_files(ModuleSpec(name="library", title="Library", model="library.book",
                                             depends=("base", "mail"), author="Turbodoo demo")))
    (addons / "library" / "models" / "library_book.py").write_text(BOOK, encoding="utf-8")
    shutil.copytree(ROOT / "tests" / "fixtures" / "addons", addons, dirs_exist_ok=True)
    (addons / "invoice.py").write_text(INVOICE, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(addons)], check=True)
    commit(addons, "The library addons", day=1)
    return addons


def write_addon(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def commit(addons: Path, message: str, day: int) -> None:
    """Everything in the folder, committed by the demo author on a fixed date (2026-11-<day>)."""
    date = f"2026-11-{day:02d}T10:00:00+00:00"
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    git = ["git", "-C", str(addons), "-c", "user.name=Turbodoo demo", "-c", "user.email=demo@example.invalid"]
    subprocess.run([*git, "add", "-A"], check=True, env=env)
    subprocess.run([*git, "commit", "-q", "-m", message], check=True, env=env)


def rasterise(svg: str, png: Path, work: Path) -> None:
    """Textual's SVG screenshot as a PNG, drawn as the terminal draws it (see above)."""
    svg = re.sub(r'font-family:[^;"]*', "font-family: Liberation Mono; letter-spacing: 0.2px", svg)
    svg = svg.replace("&#160;", " ").replace("<svg ", '<svg xml:space="preserve" ', 1)
    tmp = work / (png.stem + ".svg")
    tmp.write_text(svg, encoding="utf-8")
    subprocess.run(["rsvg-convert", str(tmp), "-o", str(png)], check=True)


def private_texts() -> list[str]:
    """What no picture may show: the home folder, a path in it, the user's name and Git identity, where Odoo
    really is."""
    texts = [str(Path.home()), "~/", "~\\", getpass.getuser(), *GIT_IDENTITY]
    for path in (ODOO, ODOO_PYTHON):
        if path.exists():
            texts += [str(path), str(path.resolve())]
    return texts


def check_private(svg: str, name: str) -> None:
    text = html.unescape(re.sub(r"<[^>]+>", "", svg)).replace("\xa0", " ")
    text = text.replace("~/.pgpass", "")  # a hint of the Odoo dialog, not a path of this machine
    found = [t for t in private_texts() if t and (t.casefold() in text.casefold())]
    if found:
        lines = [line.strip() for line in text.splitlines() if any(t.casefold() in line.casefold() for t in found)]
        raise SystemExit(f"{name}: the picture shows {found}: not saved. On the lines:\n  " + "\n  ".join(lines))


def save(app, name: str) -> None:
    svg = app.export_screenshot(title="turbodoo")
    check_private(svg, name)
    rasterise(svg, OUT / f"{name}.png", SVG_DIR)
    print("saved", name)


async def settle(pilot, n: int = 6) -> None:
    for _ in range(n):
        await pilot.pause()


async def until(pilot, pred, tries: int = 400, step: float = 0.05) -> None:
    for _ in range(tries):
        if pred():
            await settle(pilot, 3)
            return
        await pilot.pause(step)
    raise SystemExit(f"timed out: {pred}\n" + (screen(pilot.app) if pilot.app.is_running else ""))


def screen(app) -> str:
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


def app_on(path: Path, **kwargs):
    from turbodoo.tui.app import TurbodooApp

    return TurbodooApp(path, **kwargs)


ODOO = Path(os.environ.get("TURBODOO_SHOTS_ODOO", "~/workspace/odoo-community")).expanduser()
ODOO_PYTHON = Path(os.environ.get("TURBODOO_SHOTS_ODOO_PYTHON", "~/workspace/odoo19-venv/bin/python")).expanduser()


def linked_odoo(base: Path) -> Path | None:
    """The Odoo Community checkout, as the demo's ``odoo-community`` link (None when there is none)."""
    if not (ODOO / "odoo").is_dir():
        return None
    link = base / "odoo-community"
    if not link.exists():
        link.symlink_to(ODOO.resolve(), target_is_directory=True)
    return link


def odoo_python(base: Path) -> Path:
    """A virtual environment of the demo's (``odoo-venv``) on the same Python as ``TURBODOO_SHOTS_ODOO_PYTHON``,
    which sees that one's packages (Odoo's requirements) through a .pth file, and Turbodoo's basedpyright
    linked in its bin folder, so the language server is found in the interpreter's environment."""
    venv = base / "odoo-venv"
    python = venv / "bin" / "python"
    if python.exists():
        return python
    if not ODOO_PYTHON.is_file():
        raise SystemExit(f"no Python with Odoo's requirements at {ODOO_PYTHON} (TURBODOO_SHOTS_ODOO_PYTHON)")
    found = subprocess.run([str(ODOO_PYTHON), "-c", "import sys, sysconfig; print(sys._base_executable); "
                            "print(sysconfig.get_path('purelib')); print(sysconfig.get_path('platlib'))"],
                           check=True, capture_output=True, text=True).stdout.split("\n")
    subprocess.run([found[0], "-m", "venv", "--without-pip", str(venv)], check=True)
    purelib = subprocess.run([str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                             check=True, capture_output=True, text=True).stdout.strip()
    Path(purelib, "odoo-requirements.pth").write_text("\n".join(dict.fromkeys(found[1:3])) + "\n", encoding="utf-8")
    server = shutil.which("basedpyright-langserver", path=str(Path(sys.executable).parent))
    if server:
        (venv / "bin" / "basedpyright-langserver").symlink_to(server)
    return python


def setup(addons: Path):
    """Python and Odoo for the language server: the system's Python (a path of the machine's, not of a home
    folder), the demo's link to an Odoo Community checkout when there is one, and the addons folder."""
    from turbodoo.services.lsp import PythonSetup

    python = Path("/usr/bin/python3") if Path("/usr/bin/python3").is_file() else Path(sys.executable)
    return PythonSetup(python, linked_odoo(addons.parent), None, (addons,))


def copied_odoo(base: Path) -> Path:
    """A copy of the checkout's ``odoo`` package and ``odoo-bin`` as the demo's ``odoo-community``: the
    language server follows links to where they point, so going to Odoo's code needs the code in the demo."""
    if not (ODOO / "odoo").is_dir():
        raise SystemExit(f"no Odoo Community checkout at {ODOO} (TURBODOO_SHOTS_ODOO)")
    copy = base / "odoo-community"
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", "*.po", "*.pot")
    shutil.copytree(ODOO / "odoo", copy / "odoo", ignore=skip)
    shutil.copy2(ODOO / "odoo-bin", copy / "odoo-bin")
    (copy / "addons").mkdir()
    return copy


def odoo_setup(addons: Path, copy: bool = False):
    """Python and Odoo as a developer of Odoo has them: the demo's Odoo environment, and the checkout as a
    link (or, with copy, its ``odoo`` package copied into the demo)."""
    from turbodoo.services.lsp import PythonSetup

    community = copied_odoo(addons.parent) if copy else linked_odoo(addons.parent)
    if community is None:
        raise SystemExit(f"no Odoo Community checkout at {ODOO} (TURBODOO_SHOTS_ODOO)")
    return PythonSetup(odoo_python(addons.parent), community, None, (addons,))


# ------------------------------------------------------------------ shots
async def desktop(addons: Path) -> None:
    app = app_on(addons / "library" / "models" / "library_book.py", python=setup(addons))
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "class LibraryBook" in screen(app) and "LibraryBook" in screen(app))
        await settle(pilot, 10)
        save(app, "desktop")


async def new_module(addons: Path) -> None:
    app = app_on(addons)
    async with app.run_test(size=(140, 44)) as pilot:
        await until(pilot, lambda: "type to filter" in screen(app))
        await pilot.press("alt+f", "m")
        await until(pilot, lambda: "Technical name" in screen(app))
        await pilot.press("alt+t", *"helpdesk_lite", "alt+d", *"Helpdesk Lite", "alt+p", "end", *", mail")
        await pilot.press("alt+h", *"Turbodoo demo", "alt+m", *"helpdesk.ticket", "alt+e", *"Ticket")
        await settle(pilot, 6)
        save(app, "new-module-wizard")
        await pilot.press("enter")
        await until(pilot, lambda: "new files in" in screen(app))
        await pilot.press("down", "down", "down", "down", "down")
        await settle(pilot, 6)
        save(app, "new-module-preview")
        await pilot.press("escape")


async def add_fields(addons: Path) -> None:
    app = app_on(addons / "library" / "models" / "library_book.py", python=setup(addons))
    async with app.run_test(size=(140, 44)) as pilot:
        await until(pilot, lambda: "class LibraryBook" in screen(app))
        await pilot.press("alt+f", "i")
        await until(pilot, lambda: "Add field" in screen(app))
        await pilot.press("alt+n", *"published", "alt+b", *"Published on")
        await pilot.press("alt+t", "down", "down", "down", "down", "down", "space")  # Date: Down moves, Space selects
        await settle(pilot, 4)
        save(app, "add-fields")
        await pilot.press("alt+a", "enter")
        await until(pilot, lambda: "files still as shown" in screen(app))
        save(app, "add-fields-diff")
        await pilot.press("escape")


async def add_model(addons: Path) -> None:
    app = app_on(addons / "library")
    async with app.run_test(size=(140, 44)) as pilot:
        await until(pilot, lambda: "type to filter" in screen(app))
        await pilot.press("alt+f", "d")
        await until(pilot, lambda: "Module folder" in screen(app))
        await pilot.press("alt+d", *"library.loan", "alt+i", *"Loan")
        await settle(pilot, 4)
        save(app, "add-model")
        await pilot.press("enter")
        await until(pilot, lambda: "files still as shown" in screen(app))
        save(app, "add-model-diff")
        await pilot.press("escape")


async def controllers(addons: Path) -> None:
    """File > Add controller and Add OWL component (a client action), each with its diff."""
    app = app_on(addons / "library")
    async with app.run_test(size=(140, 44)) as pilot:
        await until(pilot, lambda: "type to filter" in screen(app))
        await pilot.press("alt+f", "t")
        await until(pilot, lambda: "/library/hello" in screen(app))
        await settle(pilot, 4)
        save(app, "add-controller")
        await pilot.press("enter")
        await until(pilot, lambda: "files still as shown" in screen(app))
        save(app, "add-controller-diff")
        await pilot.press("escape")
        await settle(pilot, 4)
        await pilot.press("alt+f", "w")
        await until(pilot, lambda: "Assets bundle" in screen(app))
        await pilot.press("alt+n", *"book_dashboard", "alt+o", "a")  # Options: a client action
        await settle(pilot, 4)
        save(app, "add-component")
        await pilot.press("enter")
        await until(pilot, lambda: "files still as shown" in screen(app))
        save(app, "add-component-diff")
        await pilot.press("escape")


async def live_models(addons: Path) -> None:
    """Window > Odoo models compared with an instance: the tests' fake JSON-2 server, its key and its data."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
    from fake_odoo import KEY, FakeOdoo

    write_addon(addons / MEMBER_PARTNER, {
        "__manifest__.py": "{'name': 'Library partner', 'depends': ['base']}\n",
        "__init__.py": "from . import models\n", "models/__init__.py": "from . import res_partner\n",
        "models/res_partner.py": PARTNER_LEVEL})
    server = FakeOdoo()
    try:
        settings = addons / ".turbodoo" / "settings.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps({"schema": 1, "instances": {"dev": {"database": "library", "routes": [
            {"name": "api", "kind": "json2", "url": server.url,
             "credential": {"provider": "session", "account": "admin"}}]}}}), encoding="utf-8")
        app = app_on(addons)
        async with app.run_test(size=SIZE) as pilot:
            await until(pilot, lambda: "type to filter" in screen(app))
            await pilot.press("alt+w", "m")
            await until(pilot, lambda: "3 defined" in screen(app) and "Models:" in screen(app))
            await pilot.press("ctrl+e")
            await until(pilot, lambda: "dev: compared with the folder" in screen(app))
            await pilot.press("down")
            await settle(pilot, 4)
            save(app, "odoo-models-source")
            await pilot.press("enter")
            await until(pilot, lambda: "API key or password" in screen(app))
            await pilot.press(*KEY, "enter")
            await until(pilot, lambda: "Instance dev:" in screen(app))
            await pilot.press("f5", "home", "down", "right", "down", "right")  # zoomed; res.partner unfolded
            await until(pilot, lambda: "Only in the instance (" in screen(app))
            await pilot.press("right", "down", "right")  # onto its first row, then Fields, unfolded
            await until(pilot, lambda: "library_level" in screen(app))
            await settle(pilot, 10)
            save(app, "odoo-models-live")
    finally:
        server.close()


async def models_window(addons: Path) -> None:
    app = app_on(addons)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "type to filter" in screen(app))
        await pilot.press("alt+w", "m")
        await until(pilot, lambda: "Models:" in screen(app) and "3 defined" in screen(app))
        await pilot.press(*"library.book")
        await until(pilot, lambda: "» library.book" in screen(app))
        await pilot.press("home", "down", "right")
        await until(pilot, lambda: "Fields (" in screen(app))
        await pilot.press("down", "down", "right")
        await settle(pilot, 10)
        save(app, "odoo-models")


async def frontend(addons: Path) -> None:
    app = app_on(addons / "library_web" / "static" / "src" / "js" / "book_dashboard.js")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "BookDashboard" in screen(app))
        await settle(pilot, 10)
        save(app, "frontend-js")
    app = app_on(addons / "library_web_extra" / "views" / "library_book_views.xml")
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "V view_library_book_form_ex" in screen(app))
        await settle(pilot, 10)
        save(app, "frontend-xml")


async def addons_explorer(addons: Path) -> None:
    app = app_on(addons)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "library ♦" in screen(app))
        await pilot.press("down", "down")
        await settle(pilot, 10)
        save(app, "explorer-addons")


async def completion(addons: Path) -> None:
    app = app_on(addons / "library" / "models" / "library_book.py", python=setup(addons))
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "class LibraryBook" in screen(app))
        await pilot.press("ctrl+g")
        await until(pilot, lambda: "Go to Line Number" in screen(app))
        await pilot.press("end", "backspace", "backspace", "backspace", *"14", "enter")
        await pilot.press("end", "enter", *"shelf = fields.Ch")  # Enter keeps the indentation
        await pilot.press("ctrl+space")
        await until(pilot, lambda: "Char" in screen(app) and app.active_editor().editor.completing, tries=1200)
        await settle(pilot, 20)
        save(app, "lsp-completion")
        await pilot.press("escape")
        await app.lsp_stop()


async def debugging(addons: Path) -> None:
    app = app_on(addons / "invoice.py", python=setup(addons))
    async with app.run_test(size=(140, 44)) as pilot:
        await until(pilot, lambda: "def subtotal" in screen(app))
        await pilot.press("ctrl+g")
        await until(pilot, lambda: "Go to Line Number" in screen(app))
        await pilot.press("end", "backspace", "backspace", "backspace", "5", "enter", "ctrl+f8", "ctrl+f9")
        await until(pilot, lambda: "quantity = 2" in screen(app), tries=1200)
        await settle(pilot, 10)
        save(app, "debug-script")
        await pilot.press("ctrl+f2")
        await until(pilot, lambda: "program reset" in screen(app), tries=400)
        await app.lsp_stop()


async def workspace(addons: Path) -> None:
    app = app_on(addons)
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "type to filter" in screen(app))
        await pilot.press("alt+i", "w")
        await until(pilot, lambda: "No workspace here" in screen(app))
        save(app, "workspace-none")
        await pilot.press("alt+c")
        await until(pilot, lambda: (addons / ".turbodoo" / "settings.json").is_file())
        await settle(pilot, 6)
        await pilot.press("alt+i", "w")
        await until(pilot, lambda: "No workspace here" not in screen(app) and "odoo-addons" in screen(app))
        save(app, "workspace")
        await pilot.press("escape")
        await pilot.press("alt+i", "m")
        await until(pilot, lambda: "Manage connections" in screen(app) or "Connections" in screen(app))
        await settle(pilot, 6)
        save(app, "connections")
        await pilot.press("escape")


async def to_line(pilot, app, line: int, column: int = 0) -> None:
    """Search > Go to line, then the cursor that many characters to the right of the line's start."""
    await pilot.press("ctrl+g")
    await until(pilot, lambda: "Go to Line Number" in screen(app))
    await pilot.press("end", *["backspace"] * 6, *str(line), "enter", "home")
    await settle(pilot, 2)
    await pilot.press(*["right"] * column)


async def asking(pilot, keys: tuple[str, ...], pred, times: int = 30) -> None:
    """The keys again until pred holds: the language server answers once it has read the code."""
    for _ in range(times):
        await pilot.press(*keys)
        for _ in range(40):
            if pred():
                await settle(pilot, 6)
                return
            await pilot.pause(0.1)
    raise SystemExit(f"no answer to {keys}\n" + screen(pilot.app))


async def colors(addons: Path) -> None:
    app = app_on(addons / "library" / "models" / "library_book.py", python=setup(addons))
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "class LibraryBook" in screen(app))
        await pilot.press("alt+o", "c")
        await until(pilot, lambda: "Colour depth" in screen(app))
        for _ in range(12):
            if "Amber phosphor" in screen(app):
                break
            await pilot.press("down")
            await settle(pilot, 2)
        await until(pilot, lambda: "Amber phosphor" in screen(app))
        await settle(pilot, 6)
        save(app, "colors")
        await pilot.press("escape")


async def explorer(addons: Path) -> None:
    app = app_on(addons / "library" / "models" / "library_book.py", python=setup(addons))
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "class LibraryBook" in screen(app))
        await pilot.press("f3")
        await until(pilot, lambda: "Open File" in screen(app) and "library_book.py" in screen(app))
        await settle(pilot, 6)
        save(app, "file-dialog")
        await pilot.press("escape")
        await until(pilot, lambda: "Open File" not in screen(app))
        await pilot.press("ctrl+b")
        await app.explorer().explorer_tree.reveal(addons / "library" / "__manifest__.py")
        await settle(pilot, 6)
        await pilot.press("alt+f10")
        await until(pilot, lambda: "New folder" in screen(app))
        await settle(pilot, 6)
        save(app, "explorer-menu")
        await pilot.press("escape")


async def git(addons: Path) -> None:
    from turbodoo.tui.git import CM_GIT_CHANGES, CM_GIT_HISTORY, GitChangesWindow, GitHistoryWindow

    book = addons / "library" / "models" / "library_book.py"
    text = book.read_text(encoding="utf-8")
    book.write_text(text.replace("    summary = fields.Char(compute='_compute_summary')\n", ""), encoding="utf-8")
    commit(addons, "Library addon: books, tags, partners", day=26)
    book.write_text(text, encoding="utf-8")
    commit(addons, "Library: a summary field on books", day=27)
    (addons / "library" / "models" / "res_partner.py").write_text(PARTNER, encoding="utf-8")
    commit(addons, "Library: who borrowed a book", day=28)
    book.write_text(text.replace("name = fields.Char(required=True)\n    active",
                                 "name = fields.Char(required=True, tracking=True)\n    active"), encoding="utf-8")
    partner = addons / "library" / "models" / "res_partner.py"
    partner.write_text(PARTNER.replace('    borrowed_count = fields.Integer(compute="_compute_borrowed_count")\n',
                                       '    borrowed_count = fields.Integer(compute="_compute_borrowed_count")\n'
                                       '    loan_count = fields.Integer(compute="_compute_borrowed_count")\n'),
                       encoding="utf-8")
    (addons / "library" / "NOTES.md").write_text("# Notes\n\nLoans next.\n", encoding="utf-8")
    app = app_on(partner, python=setup(addons))
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "class ResPartner" in screen(app) and app.explorer() is not None)
        tree = app.explorer().explorer_tree
        await until(pilot, lambda: tree.git_files.get(partner) == "M")
        await tree.reveal(partner)
        app.active_editor().editor.focus()
        await until(pilot, lambda: "res_partner.py M" in screen(app) and "NOTES.md ?" in screen(app))
        await settle(pilot, 10)
        save(app, "git-explorer")

        app.run_command(CM_GIT_CHANGES)
        await until(pilot, lambda: any(isinstance(w, GitChangesWindow) for w in app.windows()))
        changes = next(w for w in app.windows() if isinstance(w, GitChangesWindow))
        await until(pilot, lambda: changes.change is not None)
        changes.git_tree.focus()
        await settle(pilot, 4)
        await pilot.press("f5")  # zoomed: the whole screen
        await until(pilot, lambda: "res_partner.py" in screen(app))
        while changes.change is None or changes.change.path != "library/models/res_partner.py":
            await pilot.press("down")
            await settle(pilot, 2)
        await pilot.press("space")  # staged
        await until(pilot, lambda: changes.status.area("staged"))
        await settle(pilot, 6)
        await pilot.press("ctrl+k")
        await until(pilot, lambda: "Stage every change" in screen(app))
        await pilot.press(*"Partners: count the loans")
        await settle(pilot, 4)
        save(app, "git-commit")
        await pilot.press("escape")
        await until(pilot, lambda: "Stage every change" not in screen(app))
        changes.git_tree.focus()
        while changes.change is None or changes.change.path != "library/models/library_book.py":
            await pilot.press("down")
            await settle(pilot, 2)
        await pilot.press("tab")
        await settle(pilot, 4)
        await pilot.press("s")  # side by side
        await settle(pilot, 4)
        changes.git_tree.focus()
        await until(pilot, lambda: "+     name = fields.Char(required=True" in screen(app))
        await settle(pilot, 8)
        save(app, "git-changes")
        await pilot.press("ctrl+k")
        await until(pilot, lambda: "Stage every change" in screen(app))
        await pilot.press(*"Partners: count the loans", "ctrl+j")
        await until(pilot, lambda: "Stage every change" not in screen(app))

        app.run_command(CM_GIT_HISTORY)
        await until(pilot, lambda: any(isinstance(w, GitHistoryWindow) and w.commits for w in app.windows()))
        history = next(w for w in app.windows() if isinstance(w, GitHistoryWindow))
        await until(pilot, lambda: history.chosen_commit is not None and "count the loans" in screen(app))
        await pilot.press("f5")
        await settle(pilot, 10)
        save(app, "git-history")


async def python_intelligence(addons: Path) -> None:
    write_addon(addons / "library_member", MEMBER_ADDON)
    member = addons / "library_member" / "models" / "library_member.py"
    app = app_on(member, python=odoo_setup(addons, copy=True))
    async with app.run_test(size=SIZE) as pilot:
        await until(pilot, lambda: "class LibraryMember" in screen(app))
        await pilot.press("alt+o", "o")
        await until(pilot, lambda: "Python interpreter" in screen(app) and "Server:" in screen(app))
        await settle(pilot, 6)
        save(app, "lsp-setup")
        await pilot.press("escape")
        await until(pilot, lambda: "Python interpreter" not in screen(app))

        await to_line(pilot, app, 11, 24)  # Many2one
        await asking(pilot, ("ctrl+f1",), lambda: "class Many2one" in screen(app), times=60)
        save(app, "lsp-hover")
        await pilot.press("escape")

        await to_line(pilot, app, 12, 5)  # card_number
        await asking(pilot, ("shift+f12",), lambda: "4 references" in screen(app))
        save(app, "lsp-references")
        await pilot.press("alt+f3")
        await settle(pilot, 6)

        await to_line(pilot, app, 20)
        await pilot.press("end", "enter", *"total = card_count + 1", "home", "home")  # the indentation, then column 1
        await asking(pilot, ("alt+w", "p"), lambda: ':21:21: error: "card_' in screen(app), times=40)
        save(app, "lsp-problems")
        await pilot.press("alt+f3")
        await settle(pilot, 4)

        await to_line(pilot, app, 5, 27)  # models.Model
        await asking(pilot, ("f12",), lambda: "class Model(" in screen(app))
        await settle(pilot, 10)
        save(app, "lsp-definition")
        await app.lsp_stop()


def pg_bin(name: str) -> str:
    folders = [os.environ["TURBODOO_SHOTS_PG_BIN"]] if os.environ.get("TURBODOO_SHOTS_PG_BIN") else []
    folders += sorted((str(p) for p in Path("/usr/lib/postgresql").glob("*/bin")), reverse=True)
    found = shutil.which(name) or next((str(Path(f, name)) for f in folders if Path(f, name).is_file()), None)
    if not found:
        raise SystemExit(f"{name} not found: PostgreSQL's server programs (TURBODOO_SHOTS_PG_BIN)")
    return found


def free_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def throwaway_odoo(addons: Path, module: str, database: str):
    """A PostgreSQL of the run's own (a socket in the temporary folder, no TCP: it never connects to another
    server), a database ``database`` with ``module`` installed, and the Odoo configuration file that reaches it.
    Yields (the Python setup, the configuration file); the server stops at the end."""
    base = addons.parent
    setup_ = odoo_setup(addons)
    data, socket_dir, port = base / "pg", base / "pg-socket", free_port()
    socket_dir.mkdir()
    subprocess.run([pg_bin("initdb"), "-D", str(data), "-U", "odoo", "-A", "trust", "--no-sync"], check=True,
                   stdout=subprocess.DEVNULL)
    subprocess.run([pg_bin("pg_ctl"), "-D", str(data), "-l", str(base / "pg.log"), "-w", "-o",
                    f"-k {socket_dir} -c listen_addresses='' -p {port}", "start"], check=True,
                   stdout=subprocess.DEVNULL)
    try:
        config = base / "odoo.conf"
        config.write_text(f"[options]\ndb_host = {socket_dir}\ndb_port = {port}\ndb_user = odoo\n"
                          f"data_dir = {base / 'odoo-data'}\n", encoding="utf-8")
        community = setup_.community
        paths = ",".join(str(p) for p in (addons, community / "addons"))
        subprocess.run([str(setup_.python), str(community / "odoo-bin"), "-c", str(config), "-d", database,
                        f"--addons-path={paths}", "-i", module, "--stop-after-init",
                        "--http-interface=127.0.0.1", "--log-level=error"], check=True, cwd=community, timeout=900)
        yield setup_, config
    finally:
        subprocess.run([pg_bin("pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"], check=False,
                       stdout=subprocess.DEVNULL)


async def debug_odoo(addons: Path) -> None:
    """Odoo stopped at a breakpoint of a controller, on a throwaway PostgreSQL of the run's own."""
    module = write_addon(addons / "turbodoo_debug_demo", DEBUG_ADDON)
    with throwaway_odoo(addons, "turbodoo_debug_demo", DATABASE) as (setup_, config):
        http_port = free_port()
        app = app_on(module / "controllers" / "main.py", python=setup_)
        async with app.run_test(size=SIZE) as pilot:
            await until(pilot, lambda: "class DebugDemo" in screen(app))
            await to_line(pilot, app, 9)
            await pilot.press("ctrl+f8")
            await pilot.press("alt+r", "o")
            await until(pilot, lambda: "More arguments" in screen(app))
            await pilot.press("alt+d", *DATABASE, "alt+c", *str(config), "alt+a",
                              *f"--http-port={http_port} --gevent-port={free_port()} --http-interface=127.0.0.1")
            await pilot.press("enter")
            await until(pilot, lambda: "Start the debugger" in screen(app))
            await settle(pilot, 6)
            save(app, "debug-odoo-confirm")
            await pilot.press("enter")

            def ask() -> None:  # the request that stops in the controller
                for _ in range(600):
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{http_port}/turbodoo/partners", timeout=300).read()
                        return
                    except OSError:
                        import time
                        time.sleep(0.5)

            threading.Thread(target=ask, daemon=True).start()
            await until(pilot, lambda: "Paused at main.py:9" in screen(app), tries=6000)
            await pilot.press("f8")
            await until(pilot, lambda: "Paused at main.py:10" in screen(app), tries=1200)
            await pilot.press("f8")
            await until(pilot, lambda: "Paused at main.py:11" in screen(app) and "names = " in screen(app), tries=1200)
            await settle(pilot, 10)
            save(app, "debug-odoo")
            await pilot.press("ctrl+f2")
            await until(pilot, lambda: "program reset" in screen(app), tries=1200)
            await app.lsp_stop()


async def odoo_shell(addons: Path) -> None:
    """Run > Odoo shell on the demo's library database (a throwaway PostgreSQL of the run's own): the
    confirmation, then a book created and counted in the shell, which is undone when the shell ends."""
    with throwaway_odoo(addons, "library", SHELL_DATABASE) as (setup_, config):
        app = app_on(addons / "library" / "models" / "library_book.py", python=setup_)
        async with app.run_test(size=SIZE) as pilot:
            await until(pilot, lambda: "class LibraryBook" in screen(app))
            await pilot.press("alt+r", "h")
            await until(pilot, lambda: "More arguments" in screen(app))
            await pilot.press("alt+d", *SHELL_DATABASE, "alt+c", *str(config), "alt+a",
                              *"--shell-interface=python --log-level=warn")
            await pilot.press("enter")
            await until(pilot, lambda: "Open an Odoo shell" in screen(app))
            await settle(pilot, 6)
            save(app, "odoo-shell-confirm")
            await pilot.press("enter")
            await until(pilot, lambda: ">>> " in screen(app), tries=1200)
            # The shell starts by listing its variables, with where the odoo package really is (the checkout
            # behind the demo's link): Ctrl+L, readline's clear-screen, as a user would.
            await pilot.press("ctrl+l")
            await until(pilot, lambda: "<module 'odoo'" not in screen(app), tries=200)
            for line in ("book = env['library.book'].create({'name': 'Dune', 'pages': 412})", "book.summary",
                         "env['library.book'].search_count([])"):
                before = screen(app).count(">>> ")
                await pilot.press(*line, "enter")
                await until(pilot, lambda: screen(app).count(">>> ") > before, tries=600)
            await settle(pilot, 6)
            save(app, "odoo-shell")
            await pilot.press(*"exit()", "enter")
            await until(pilot, lambda: not app.running_shells(), tries=600)
            await app.lsp_stop()


async def shell_assist(addons: Path) -> None:
    """The Odoo shell's assistant on the demo's library database: half a line typed, then Ctrl+] and Ctrl+Space,
    library.book's tag_ids walked into library.tag, its name about to be written at the prompt."""
    from turbodoo.tui.shell_assist import AssistDialog

    with throwaway_odoo(addons, "library", SHELL_DATABASE) as (setup_, config):
        app = app_on(addons / "library" / "models" / "library_book.py", python=setup_)
        async with app.run_test(size=SIZE) as pilot:
            await until(pilot, lambda: "class LibraryBook" in screen(app))
            await pilot.press("alt+r", "h")
            await until(pilot, lambda: "More arguments" in screen(app))
            await pilot.press("alt+d", *SHELL_DATABASE, "alt+c", *str(config), "alt+a",
                              *"--shell-interface=python --log-level=warn")
            await pilot.press("enter")
            await until(pilot, lambda: "Open an Odoo shell" in screen(app))
            await pilot.press("enter")
            await until(pilot, lambda: ">>> " in screen(app), tries=1200)
            await pilot.press("ctrl+l")  # the start's variables name the checkout's real path: odoo_shell's note
            await until(pilot, lambda: "<module 'odoo'" not in screen(app), tries=200)
            await pilot.press(*"env['library.book'].search([]).mapped('")

            def picker():
                dialog = getattr(app.screen, "dialog", None)
                return dialog if isinstance(dialog, AssistDialog) and dialog.is_mounted else None

            await pilot.press("ctrl+right_square_bracket", "ctrl+space")
            await until(pilot, lambda: picker() is not None and bool(picker().models), tries=600)
            await pilot.press(*"library.book")
            await settle(pilot, 2)
            await pilot.press("enter")
            await until(pilot, lambda: bool(picker().fields), tries=600)
            if picker().model != "library.book":
                raise SystemExit(f"shell_assist: opened {picker().model}, not library.book")
            await pilot.press(*"tag_ids")
            await settle(pilot, 2)
            await pilot.press("enter")
            await until(pilot, lambda: bool(picker().steps) and bool(picker().fields), tries=600)
            if picker().steps != [("tag_ids", "library.tag")]:
                raise SystemExit(f"shell_assist: walked {picker().steps}, not library.book's tag_ids")
            await pilot.press(*"name", "down")  # display_name, then name
            await settle(pilot, 6)
            save(app, "odoo-shell-assist")
            await pilot.press("enter")
            await until(pilot, lambda: picker() is None, tries=200)
            await pilot.press(*"')", "enter", *"exit()", "enter")
            await until(pilot, lambda: not app.running_shells(), tries=600)
            await app.lsp_stop()


async def oql(addons: Path) -> None:
    """OQL on the tests' fake JSON-2 server with demo partners: a .oql file with a problem underlined and
    completion along a path, the console with a query's results, and the confirmation of an UPDATE."""
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
    from fake_odoo import KEY, FakeOdoo

    from turbodoo.services import settings as store
    from turbodoo.tui.oql_console import ChangeDialog

    def field(kind: str, relation: str | None = None) -> dict:
        return {"type": kind, "string": None, "relation": relation, "store": True, "readonly": False}

    server = FakeOdoo()
    server.fields["res.partner"] = {
        "name": field("char"), "email": field("char"), "display_name": field("char"), "active": field("boolean"),
        "city": field("char"), "credit_limit": field("float"), "country_id": field("many2one", "res.country")}
    server.fields["res.country"] = {"name": field("char"), "code": field("char"), "display_name": field("char")}
    for fields in server.fields.values():
        for name, spec in fields.items():
            spec["string"] = name.replace("_id", "").replace("_", " ").capitalize()
    server.records["res.country"] = [{"id": 1, "name": "Suriname", "code": "SR"},
                                     {"id": 2, "name": "Netherlands", "code": "NL"},
                                     {"id": 3, "name": "Belgium", "code": "BE"}]
    people = [("Anna Peters", "Paramaribo", 1, 500.0), ("Bram de Vries", "Utrecht", 2, 0.0),
              ("Carla Mendes", "Paramaribo", 1, 1200.0), ("Dirk Janssens", "Ghent", 3, 250.0),
              ("Eva Kromo", "Nieuw Nickerie", 1, 0.0), ("Femke Bakker", "Leiden", 2, 800.0),
              ("Gerda Wong", "Paramaribo", 1, 300.0), ("Hugo Claes", "Antwerp", 3, 0.0)]
    server.records["res.partner"] = [
        {"id": 40 + n, "name": name, "email": name.split()[0].lower() + "@example.com", "active": True,
         "city": city, "credit_limit": limit, "country_id": country}
        for n, (name, city, country, limit) in enumerate(people)]
    os.environ["ODOO_KEY"] = KEY
    try:
        settings = addons / ".turbodoo" / "settings.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps({"schema": 1, "instances": {"dev": {"database": "library", "routes": [
            {"name": "api", "kind": "json2", "url": server.url, "writes": True,
             "credential": {"provider": "env", "variable": "ODOO_KEY"}}]}}}), encoding="utf-8")
        store.trust(addons)
        query = addons / "queries" / "partners.oql"
        query.parent.mkdir(exist_ok=True)
        query.write_text("-- turbodoo: instance=dev\n-- Partners in Suriname, by credit limit\n"
                         "SELECT name, city, credt_limit\nFROM res.partner\n"
                         "WHERE country_id.code = 'SR'\nORDER BY credit_limit DESC;\n",
                         encoding="utf-8")
        app = app_on(query)
        async with app.run_test(size=SIZE) as pilot:
            await until(pilot, lambda: "Partners in Suriname" in screen(app))
            window = next(w for w in app.editors() if w.path == query)
            await pilot.press("f5")  # zoomed
            editor = window.editor
            editor.focus()
            editor.move_cursor((4, 17))  # after "country_id.": res.partner's and res.country's fields are read
            await pilot.press("ctrl+space")
            await until(pilot, lambda: any("credt_limit" in d.message for d in editor.diagnostics))
            await until(pilot, lambda: editor.completing)
            await settle(pilot, 6)
            save(app, "oql-editor")
            await pilot.press("escape")

            console = app.oql_console("dev")
            await until(pilot, lambda: console.is_mounted and app.focused is console.editor)
            await pilot.press("f5")
            console.editor.load_text("SELECT name, city, country_id, credit_limit\nFROM res.partner\n"
                                     "WHERE active = TRUE\nORDER BY name")
            console.editor.move_cursor((3, 13))
            await pilot.press("ctrl+f9")
            await until(pilot, lambda: console.table is not None and len(console.table.records) == 8
                        and "8 of 8 rows" in screen(app))
            console.table.focus()
            await settle(pilot, 6)
            save(app, "oql-console")

            console.editor.load_text("UPDATE res.partner\nSET credit_limit = 100\n"
                                     "WHERE country_id.code = 'SR' AND credit_limit = 0")
            console.editor.focus()
            console.editor.move_cursor((0, 3))
            await pilot.press("ctrl+f9")
            await until(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), ChangeDialog)
                        and app.screen.dialog.cancel_selected)
            await settle(pilot, 6)
            save(app, "oql-confirm")
            await pilot.press("escape")
            await until(pilot, lambda: "Cancelled" in screen(app))
    finally:
        server.close()


MEMBER_PARTNER = "library_partner"  # extends res.partner, for the comparison with an instance
PARTNER_LEVEL = '''from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    library_level = fields.Integer()
'''
DATABASE = "turbodoo_debug_demo"
SHELL_DATABASE = "library_demo"
SHOTS = [desktop, addons_explorer, new_module, add_model, add_fields, controllers, models_window, live_models,
         frontend, completion, debugging, workspace, colors, explorer, git, python_intelligence,
         debug_odoo, odoo_shell, shell_assist, oql]


async def run(names: set[str], base: Path) -> None:
    for fn in SHOTS:
        if not names or fn.__name__ in names:
            folder = base / fn.__name__
            addons = demo_folder(folder)
            os.chdir(addons)
            await fn(addons)


GIT_IDENTITY: list[str] = []  # the user's own Git name and email, read before the run hides them


def configure(work: Path) -> None:
    """No personal settings in the pictures: preferences, histories and global settings of the run's own, and
    a Git configuration of its own (the demo author, a fixed date for what is committed from the app)."""
    for key in ("user.name", "user.email"):
        found = subprocess.run(["git", "config", "--get", key], capture_output=True, text=True).stdout.strip()
        if found:
            GIT_IDENTITY.append(found)
    gitconfig = work / "gitconfig"
    gitconfig.write_text("[user]\n\tname = Turbodoo demo\n\temail = demo@example.invalid\n[init]\n"
                         "\tdefaultBranch = main\n", encoding="utf-8")
    os.environ.update({"GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1",
                       "GIT_AUTHOR_DATE": "2026-11-29T10:00:00+00:00",
                       "GIT_COMMITTER_DATE": "2026-11-29T10:00:00+00:00"})
    os.environ["XDG_CONFIG_HOME"] = str(work / "config")
    os.environ["APPDATA"] = str(work / "config")
    (work / "config" / "turbodoo").mkdir(parents=True)
    (work / "config" / "turbodoo" / "preferences.json").write_text(json.dumps({"palette": PALETTE}),
                                                                    encoding="utf-8")


def work_root() -> str | None:
    """Where the demo is made: a folder of the machine's, not the TMPDIR of a session or a profile's
    temporary folder, whose path would show: TURBODOO_SHOTS_TMP (such as /var/tmp), else /tmp."""
    return os.environ.get("TURBODOO_SHOTS_TMP") or ("/tmp" if os.name == "posix" and Path("/tmp").is_dir() else None)


def main() -> None:
    global OUT, SVG_DIR
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path, help="folder for the PNGs (the wiki's images/)")
    parser.add_argument("shots", nargs="*", help="only these: " + ", ".join(fn.__name__ for fn in SHOTS))
    args = parser.parse_args()
    if not shutil.which("rsvg-convert"):
        sys.exit("rsvg-convert not found in PATH")
    unknown = set(args.shots) - {fn.__name__ for fn in SHOTS}
    if unknown:
        sys.exit(f"unknown shots: {', '.join(sorted(unknown))}")
    OUT = args.out.resolve()
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="turbodoo-shots-", dir=work_root()) as work:
        configure(Path(work))
        SVG_DIR = Path(work)
        asyncio.run(run(set(args.shots), Path(work) / "demo"))


if __name__ == "__main__":
    main()
