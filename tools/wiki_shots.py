# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, tools/wiki_shots.py (rasterise, save, settle, until, main), dd1d00891f1e98bab93c8aa1c8ac1f696000568c;
# changes: Turbodoo's app and its own shots, on a synthetic demo set of Odoo addons built in a temporary folder.
"""Screenshots of the wiki manual, taken from the real app on a demo folder of Odoo addons.

    .venv/bin/python tools/wiki_shots.py --out ../turbodoo.wiki/images [shot ...]

Each shot drives Turbodoo with Textual's Pilot, exports an SVG and converts it to PNG with rsvg-convert.
The demo addons are synthetic (``demo_folder``: a generated ``library`` module with more fields, and the
frontend addons of ``tests/fixtures/addons``), made in a temporary folder: nothing of the user's is shown
or changed. The language server shots need basedpyright (``pip install -e '.[python]'``).

Needs rsvg-convert (librsvg) and the Liberation Mono font. Two fixes are applied to the SVG so that it
rasterises like the terminal: Liberation Mono advances 12.0px per cell where Textual lays out 12.2px,
hence letter-spacing 0.2px; and librsvg drops a text span's leading no-break space, hence plain spaces
with xml:space="preserve".
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
    subprocess.run(["git", "-C", str(addons), "-c", "user.name=Turbodoo demo", "-c", "user.email=demo@example.invalid",
                    "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(addons), "-c", "user.name=Turbodoo demo", "-c", "user.email=demo@example.invalid",
                    "commit", "-q", "-m", "The library addons"], check=True)
    return addons


def rasterise(svg: str, png: Path, work: Path) -> None:
    """Textual's SVG screenshot as a PNG, drawn as the terminal draws it (see above)."""
    svg = re.sub(r'font-family:[^;"]*', "font-family: Liberation Mono; letter-spacing: 0.2px", svg)
    svg = svg.replace("&#160;", " ").replace("<svg ", '<svg xml:space="preserve" ', 1)
    tmp = work / (png.stem + ".svg")
    tmp.write_text(svg, encoding="utf-8")
    subprocess.run(["rsvg-convert", str(tmp), "-o", str(png)], check=True)


def save(app, name: str) -> None:
    rasterise(app.export_screenshot(title="turbodoo"), OUT / f"{name}.png", SVG_DIR)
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
    raise SystemExit(f"timed out: {pred}")


def screen(app) -> str:
    return "\n".join(strip.text for strip in app.screen._compositor.render_strips())


def app_on(path: Path, **kwargs):
    from turbodoo.tui.app import TurbodooApp

    return TurbodooApp(path, **kwargs)


ODOO = Path(os.environ.get("TURBODOO_SHOTS_ODOO", "~/workspace/odoo-community")).expanduser()


def setup(addons: Path):
    """Python and Odoo for the language server: this Python, an Odoo Community checkout when there is one
    (``TURBODOO_SHOTS_ODOO``), and the addons folder as custom addons."""
    from turbodoo.services.lsp import PythonSetup

    # the system's Python when there is one: a path of the machine's, not of a home folder, in the pictures
    python = Path("/usr/bin/python3") if Path("/usr/bin/python3").is_file() else Path(sys.executable)
    return PythonSetup(python, ODOO if (ODOO / "odoo").is_dir() else None, None, (addons,))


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
        await until(pilot, lambda: "Apply writes" in screen(app))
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
        await until(pilot, lambda: "Apply writes" in screen(app))
        save(app, "add-model-diff")
        await pilot.press("escape")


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


SHOTS = [desktop, addons_explorer, new_module, add_model, add_fields, models_window, frontend, completion,
         debugging, workspace]


async def run(names: set[str], base: Path) -> None:
    for fn in SHOTS:
        if not names or fn.__name__ in names:
            folder = base / fn.__name__
            addons = demo_folder(folder)
            os.chdir(addons)
            await fn(addons)


def configure(work: Path) -> None:
    """No personal settings in the pictures: preferences, histories and global settings of the run's own."""
    os.environ["XDG_CONFIG_HOME"] = str(work / "config")
    os.environ["APPDATA"] = str(work / "config")
    (work / "config" / "turbodoo").mkdir(parents=True)
    (work / "config" / "turbodoo" / "preferences.json").write_text(json.dumps({"palette": PALETTE}),
                                                                    encoding="utf-8")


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
    with tempfile.TemporaryDirectory() as work:
        configure(Path(work))
        SVG_DIR = Path(work)
        asyncio.run(run(set(args.shots), Path(work) / "demo"))


if __name__ == "__main__":
    main()
