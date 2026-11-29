# SPDX-License-Identifier: GPL-3.0-or-later
"""File > New Odoo module: the generated files per Odoo series, the names it accepts, where it may write, and
that it never writes over anything; then the wizard in the IDE, from the menu to the files open for editing."""

from __future__ import annotations

import ast
import csv
import io
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from helpers import wait_for
from turbodoo.core.odoo_scaffold import GeneratedFile, ModuleSpec, SpecProblem, module_files, parse_depends
from turbodoo.services import scaffold
from turbodoo.services.scaffold import ScaffoldError

SPEC = dict(name="library", title="Library & Co", depends=("base", "mail"), model="library.book",
            model_title="Book", author="Turbodoo tests")


def _files(series: str, **changes) -> dict[str, str]:
    return {f.path: f.text for f in module_files(ModuleSpec(series=series, **{**SPEC, **changes}))}


@pytest.mark.parametrize("series, access, header", [
    ("19.0", "security/ir.model.access.csv", "id,name,model_id:id,group_id:id,perm_read,perm_write,perm_create,perm_unlink"),
    ("20.0", "security/ir.access.csv", "id,name,model_id,group_id/id,operation,domain"),
])
def test_a_module_is_ordinary_odoo_source_in_the_series_conventions(series: str, access: str, header: str):
    files = _files(series)
    assert files == _files(series)  # deterministic: the same choices, the same bytes
    assert sorted(files) == sorted(f"library/{p}" for p in (
        "__init__.py", "__manifest__.py", "models/__init__.py", "models/library_book.py", access,
        "views/library_book_views.xml"))
    manifest = ast.literal_eval(files["library/__manifest__.py"])
    assert manifest["version"] == f"{series}.1.0.0" and manifest["depends"] == ["base", "mail"]
    assert manifest["name"] == "Library & Co" and manifest["author"] and manifest["license"] == "LGPL-3"
    # Odoo 19's addons list the access rights first; Odoo 20's, after the views
    assert manifest["data"] == ([access, "views/library_book_views.xml"] if series == "19.0"
                                else ["views/library_book_views.xml", access])
    assert all(f"library/{d}" in files for d in manifest["data"])
    for path, text in files.items():
        if path.endswith(".py"):
            ast.parse(text, path)
    model = ast.parse(files["library/models/library_book.py"]).body[1]
    assert isinstance(model, ast.ClassDef) and model.name == "LibraryBook"
    assert "_name = 'library.book'" in files["library/models/library_book.py"]
    rows = list(csv.reader(io.StringIO(files[f"library/{access}"])))
    assert ",".join(rows[0]) == header and len(rows) == 2
    assert rows[1][2] == ("model_library_book" if series == "19.0" else "library.book")
    views = ET.fromstring(files["library/views/library_book_views.xml"].encode())
    arches = [r.find("field[@name='arch']")[0].tag for r in views.iter("record") if r.get("model") == "ir.ui.view"]
    assert arches == ["list", "form", "search"]  # <list>: <tree> is no longer a view type
    assert "<tree" not in files["library/views/library_book_views.xml"] and "tree" not in str(manifest)
    assert views.find("record[@model='ir.actions.act_window']/field[@name='view_mode']").text == "list,form"
    menus = views.findall("menuitem")
    assert [m.get("id") for m in menus] == ["menu_root", "menu_library_book"] and menus[0].get("name") == "Library & Co"

    bare = _files(series, model="")  # no model: a package, a manifest and an empty models package
    assert sorted(bare) == ["library/__init__.py", "library/__manifest__.py", "library/models/__init__.py"]
    assert "data" not in ast.literal_eval(bare["library/__manifest__.py"])
    no_views = _files(series, views=False)
    assert ast.literal_eval(no_views["library/__manifest__.py"])["data"] == [access]


def test_names_are_checked_before_anything_is_generated():
    assert parse_depends(" sale, mail  sale ") == ("sale", "mail") and parse_depends("") == ("base",)
    for changes, why in (({"name": "../evil"}, "technical name"), ({"name": "My-Module"}, "technical name"),
                         ({"name": "class"}, "cannot be a module"), ({"title": " "}, "display name"),
                         ({"author": ""}, "author"), ({"series": "18.0"}, "not one of"),
                         ({"depends": ("base", "x/../y")}, "Dependency"), ({"depends": ("library",)}, "itself"),
                         ({"model": "book"}, "dotted"), ({"model": "Library.Book"}, "dotted"),
                         ({"model": "library.book; drop"}, "dotted"), ({"model": "a." + "b" * 70}, "longer"),
                         ({"title": "two\nlines"}, "one line")):
        with pytest.raises(SpecProblem, match=why):
            module_files(ModuleSpec(**{**SPEC, "series": "19.0", **changes}))


def test_it_writes_only_inside_the_addons_folder_and_never_over_anything(tmp_path: Path):
    root = tmp_path / "addons"
    root.mkdir()
    files = module_files(ModuleSpec(**SPEC))
    written = scaffold.generate(root, files)
    assert [p.relative_to(root.resolve()).as_posix() for p in written] == [f.path for f in files]
    assert (root / "library/models/library_book.py").read_text() == files[3].text

    handwritten = root / "library/models/library_book.py"
    handwritten.write_text("# mine\n")
    with pytest.raises(ScaffoldError, match="already exists"):
        scaffold.generate(root, files)  # the module is there: not one byte over it
    assert handwritten.read_text() == "# mine\n"

    for bad in ("../outside/__init__.py", "/etc/x.py", "library\\..\\x.py"):
        with pytest.raises(ScaffoldError, match="inside|outside"):
            scaffold.plan(root, [GeneratedFile(bad, "")])
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    try:
        (root / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:  # Windows without the privilege for symbolic links
        pass
    else:
        with pytest.raises(ScaffoldError, match="outside"):
            scaffold.plan(root, [GeneratedFile("linked/__init__.py", "")])
    with pytest.raises(ScaffoldError, match="not a folder"):
        scaffold.plan(tmp_path / "missing", files)

    (root / "empty").mkdir()  # an empty folder of that name is fine
    planned = scaffold.plan(root, module_files(ModuleSpec(**{**SPEC, "name": "empty", "model": "empty.book"})))
    (root / "empty/models").mkdir()  # a file appears after the preview, before Generate
    (root / "empty/models/empty_book.py").write_text("# appeared after the preview\n")
    with pytest.raises(ScaffoldError, match="appeared meanwhile"):
        scaffold.write(planned)  # exclusive creation: the late file stays, the files written before it go
    assert (root / "empty/models/empty_book.py").read_text() == "# appeared after the preview\n"
    assert sorted(p.relative_to(root).as_posix() for p in (root / "empty").rglob("*")) == [
        "empty/models", "empty/models/empty_book.py"]


@pytest.mark.timeout(60)
async def test_the_wizard_previews_generates_and_opens_the_module(tmp_path: Path):
    from textual_vision.constants import Command

    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.dialogs import DialogScreen
    from turbodoo.tui.scaffold import CM_GENERATE, CM_NEW_MODULE, ModuleDialog, PreviewDialog

    root = (tmp_path / "addons").resolve()
    root.mkdir()
    app = TurbodooApp(root)
    async with app.run_test(size=(140, 44)) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the Explorer")
        app.run_command(CM_NEW_MODULE)
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), ModuleDialog)
                       and app.screen.dialog.is_mounted, what="the wizard")  # a dialog ends only once mounted
        wizard = app.screen.dialog
        assert Path(wizard.root_line.data).expanduser() == root
        wizard.name_line.data = "library"
        wizard.author_line.data = "Turbodoo tests"
        wizard.model_line.data = "library.book"
        wizard.end_modal(Command.OK)
        assert "display name" in str(wizard.hint.render())  # refused: nothing shown, nothing written
        wizard.title_line.data = "Library"
        wizard.series.value = 2  # Odoo 20
        wizard.end_modal(Command.OK)
        await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), PreviewDialog)
                       and app.screen.dialog.is_mounted, what="the preview")
        preview = app.screen.dialog
        assert "library/security/ir.access.csv" in [f.path for f in preview.files]
        assert not (root / "library").exists()  # the preview writes nothing
        preview.list.focus_item(preview.paths.index("views/library_book_views.xml"))
        assert "<list string=\"Library Book\">" in preview.view.text and preview.view.read_only
        preview.end_modal(CM_GENERATE)
        await wait_for(pilot, lambda: len(app.editors()) == 2, what="the model and views opened")
        assert not isinstance(app.screen, DialogScreen)
        assert sorted(w.path.name for w in app.editors()) == ["library_book.py", "library_book_views.xml"]
        assert (root / "library/__manifest__.py").is_file()
        tree = app.explorer().explorer_tree
        await wait_for(pilot, lambda: tree.selected_path == root / "library/__manifest__.py", what="the reveal")
        model = app.active_editor()
        assert model is not None and model.path.name == "library_book.py"  # the model in front
        assert not model.editor.read_only  # editable at once
        model.editor.insert("# edited\n", (0, 0))
        assert model.dirty

