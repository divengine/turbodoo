# SPDX-License-Identifier: GPL-3.0-or-later
"""The addon inventory (#5): manifests read as data and never run, the files grouped, every odd folder a
diagnostic and not a crash; the CLI's ``turbodoo addons``; the Explorer's addon marks and summary."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

from helpers import wait_for
from turbodoo.cli.main import main
from turbodoo.core.addons import Code, Severity, group_of, load_order, parse_manifest
from turbodoo.core.capabilities import Capability, State
from turbodoo.core.problems import ErrorCode
from turbodoo.core.workspace import SourceRoot
from turbodoo.core.sessions import SourceSession
from turbodoo.services.addons import Bounds, read_addon, scan, scan_source

MANIFEST = """{
    'name': 'Library',
    'version': '19.0.1.0.0',
    'depends': ['base', 'mail'],
    'data': ['security/ir.model.access.csv', 'views/book_views.xml'],
    'assets': {'web.assets_backend': ['library/static/src/**/*', ('remove', 'library/static/src/x.js')]},
    'license': 'LGPL-3',
}
"""


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def addons_fixture(root: Path) -> Path:
    """A folder of addons with one of each kind of trouble."""
    return write(root, {
        "library/__manifest__.py": MANIFEST,
        "library/__init__.py": "from . import models\n",
        "library/models/__init__.py": "",
        "library/models/book.py": "from odoo import models\n",
        "library/security/ir.model.access.csv": "id\n",
        "library/views/book_views.xml": "<odoo/>\n",
        "library/static/src/book.js": "",
        "library/i18n/es.po": "",
        "library/tests/test_book.py": "",
        "library/README.md": "",
        "mail/__manifest__.py": "{'name': 'Mail', 'depends': ['base']}",
        "mail/__init__.py": "",
        "broken/__manifest__.py": "{'name': 'Broken',\n",
        "evil/__manifest__.py": "__import__('pathlib').Path('PWNED').touch() or {'name': 'Evil'}",
        "evil/__init__.py": "",
        "listy/__manifest__.py": "['not', 'a', 'dict']",
        "incomplete/__manifest__.py": "{'version': 5, 'data': ['views/missing.xml']}",
        "old_style/__openerp__.py": "{'name': 'Old'}",
        "not_an_addon/notes.txt": "",
        "vendor/oca/.git/HEAD": "ref: refs/heads/main\n",
        "vendor/oca/web_tree/__manifest__.py": "{'name': 'Tree', 'depends': ['web']}",
        "vendor/oca/web_tree/__init__.py": "",
        "vendor/oca/web_tree/sub/__manifest__.py": "{'name': 'Nested'}",
        "copy/mail/__manifest__.py": "{'name': 'Mail again'}",
        "copy/mail/__init__.py": "",
        ".hidden/ghost/__manifest__.py": "{'name': 'Ghost'}",
    })


def codes(diagnostics) -> set[str]:
    return {d.code.value for d in diagnostics}


def test_a_manifest_is_read_as_data_and_never_run(tmp_path: Path, monkeypatch):
    manifest, problems = parse_manifest(MANIFEST)
    assert problems == [] and manifest.name == "Library" and manifest.version == "19.0.1.0.0"
    assert manifest.depends == ("base", "mail") and manifest.installable and not manifest.application
    assert manifest.assets == {"web.assets_backend": ("library/static/src/**/*", "remove library/static/src/x.js")}
    monkeypatch.chdir(tmp_path)
    for text, code in (("__import__('os').system('touch PWNED')", Code.MANIFEST_NOT_LITERAL),
                       ("{'name': open('PWNED', 'w')}", Code.MANIFEST_NOT_LITERAL),
                       ("{'name': 'x'", Code.MANIFEST_SYNTAX), ("('a', 'b')", Code.MANIFEST_NOT_DICT),
                       ("x" * (600 * 1024), Code.MANIFEST_TOO_LARGE)):
        assert parse_manifest(text)[0] is None and parse_manifest(text)[1][0].code is code
    assert not (tmp_path / "PWNED").exists()
    # wrong types are warnings; a set of assets (Odoo accepts one) is sorted
    manifest, problems = parse_manifest("{'depends': 'base', 'installable': 1, 'assets': {'b': {'z', 'a'}}}")
    assert manifest.depends == () and manifest.assets == {"b": ("a", "z")}
    assert [d.code for d in problems] == [Code.MANIFEST_BAD_VALUE, Code.MANIFEST_BAD_VALUE, Code.MANIFEST_NO_NAME]


def test_files_fall_into_groups():
    assert [group_of(p) for p in ("models/a.py", "tests/test_a.py", "views/a.xml", "data/a.csv",
                                  "security/ir.model.access.csv", "static/src/a.js", "i18n/es.po", "README.md",
                                  "__init__.py")] == [
        "python", "tests", "xml", "csv", "security", "static", "i18n", "other", "python"]


def test_the_scan_finds_addons_and_reports_the_rest(tmp_path: Path, monkeypatch):
    root = addons_fixture(tmp_path / "addons")
    monkeypatch.chdir(tmp_path)
    inventory = scan(root)
    assert not (tmp_path / "PWNED").exists() and not (root / "evil/PWNED").exists()
    assert [a.path for a in inventory.addons] == [
        "broken", "copy/mail", "evil", "incomplete", "library", "listy", "mail", "vendor/oca/web_tree"]
    library = inventory.addon_at("library")
    assert library.ok and library.diagnostics == () and library.title == "Library"
    assert library.files.counts == {"python": 4, "tests": 1, "xml": 1, "security": 1, "static": 1, "i18n": 1,
                                    "other": 1}
    assert "library 19.0.1.0.0 · Library · depends base, mail · 4 python" in library.summary()
    assert codes(inventory.addon_at("broken").diagnostics) == {"manifest_syntax", "no_init"}
    assert codes(inventory.addon_at("evil").diagnostics) == {"manifest_not_literal"}
    assert codes(inventory.addon_at("listy").diagnostics) == {"manifest_not_dict", "no_init"}
    assert codes(inventory.addon_at("incomplete").diagnostics) == {"manifest_bad_value", "manifest_no_name",
                                                                   "no_init", "missing_file"}
    assert codes(inventory.addon_at("vendor/oca/web_tree").diagnostics) == {"nested_addon"}
    by_code = {d.code: d for d in inventory.diagnostics}
    assert by_code[Code.LEGACY_MANIFEST].path == "old_style"
    assert by_code[Code.NESTED_REPOSITORY].path == "vendor/oca"
    assert by_code[Code.DUPLICATE_ADDON].path == "mail" and "copy/mail" in by_code[Code.DUPLICATE_ADDON].message
    unknown = [d for d in inventory.diagnostics if d.code is Code.UNKNOWN_DEPENDENCY]
    assert [d.message.split()[0] for d in unknown] == ["'base'", "'web'"]  # maybe in another addons path
    assert {d.severity for d in unknown} == {Severity.INFO}
    # stable: the same folder, the same result
    assert json.dumps(scan(root).to_dict()) == json.dumps(inventory.to_dict())
    assert load_order(inventory).index("mail") < load_order(inventory).index("library")


def test_one_addon_bounds_and_folders_that_cannot_be_read(tmp_path: Path):
    root = addons_fixture(tmp_path / "addons")
    alone = scan(root / "library")  # an addon opened by itself
    assert [a.path for a in alone.addons] == ["library"] and alone.root == str(root)
    assert scan(tmp_path / "nowhere").diagnostics[0].code is Code.NOT_FOUND
    small = scan(root, Bounds(max_addons=2))
    assert small.truncated and len(small.addons) == 2 and Code.TRUNCATED in {d.code for d in small.diagnostics}
    assert read_addon(root / "library", bounds=Bounds(max_files=2)).files_truncated
    assert [a.path for a in scan(root, Bounds(max_depth=1)).addons] == [
        "broken", "evil", "incomplete", "library", "listy", "mail"]
    assert read_addon(root / "not_an_addon") is None
    if sys.platform == "win32":  # chmod cannot take a folder's read right away on Windows
        return
    if os.geteuid() == 0:
        pytest.skip("root reads every folder")
    locked = root / "locked"
    write(locked, {"x/__manifest__.py": "{}"})
    locked.chmod(0)
    try:
        inventory = scan(root)
        assert any(d.code is Code.PERMISSION_DENIED and d.path == "locked" for d in inventory.diagnostics)
        session = SourceSession(SourceRoot("custom", str(root)))
        assert scan_source(session, root).ok
        assert session.report.capability(Capability.SOURCE_READ).state is State.SUPPORTED
        refused = scan_source(SourceSession(SourceRoot("locked", str(locked))), locked)
        assert not refused.ok and refused.problems[0].code is ErrorCode.ACCESS_DENIED
    finally:
        locked.chmod(0o755)


def test_the_cli_lists_the_addons(tmp_path: Path, monkeypatch):
    root = addons_fixture(tmp_path / "addons")
    out, err = io.StringIO(), io.StringIO()
    assert main(["addons", str(root)], out=out, err=err) == 0
    text = out.getvalue()
    assert "library" in text and "depends: base, mail" in text and "8 addons in" in text
    assert "error: not valid Python" in text
    out = io.StringIO()
    assert main(["addons", str(root / "library"), "--json", "--files"], out=out) == 0
    data = json.loads(out.getvalue())
    assert data["schema"] == 1 and data["addons"][0]["files"]["xml"] == ["views/book_views.xml"]
    assert main(["addons", str(tmp_path / "nowhere")], out=io.StringIO(), err=err) == 2
    # a folder called "addons" is still the command, not the TUI on that folder
    monkeypatch.chdir(tmp_path)
    out = io.StringIO()
    assert main(["addons"], out=out) == 0 and "in " + str(tmp_path) in out.getvalue()


@pytest.mark.timeout(60)
async def test_the_explorer_marks_addons_and_sums_them_up(tmp_path: Path):
    from turbodoo.tui.app import TurbodooApp

    root = addons_fixture(tmp_path / "addons").resolve()
    app = TurbodooApp(root)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the Explorer")
        tree = app.explorer().explorer_tree
        await wait_for(pilot, lambda: any(c.data.path == root / "library" for c in tree.root.children),
                       what="the folder listed")
        node = next(c for c in tree.root.children if c.data.path == root / "library")
        assert tree.addon_mark(root / "library") == "19.0.1.0.0" and tree.addon_mark(root / "not_an_addon") is None
        assert tree.addon_mark(root / "broken") == "?"
        label = tree.render_label(node, tree.get_component_rich_style("tree--label"), tree.get_component_rich_style(
            "tree--label"))
        assert label.plain.endswith("library ♦ 19.0.1.0.0")
        app.show_explorer()
        await wait_for(pilot, lambda: app.active_window() is app.explorer(), what="the Explorer active")
        tree.move_cursor(node)
        await wait_for(pilot, lambda: "depends base, mail" in app.status_line._hint_text, what="the summary")
        assert tree.hint().startswith("library 19.0.1.0.0 · Library")
