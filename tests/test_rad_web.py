# SPDX-License-Identifier: GPL-3.0-or-later
"""Add controller and Add OWL component: the files per Odoo series, the manifest's assets edited minimally, the
refusals, the same plan for the same input, the apply that writes only what was previewed, and the dialogs."""

from __future__ import annotations

import ast
import difflib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from helpers import wait_for
from turbodoo.core import odoo_edit as edit
from turbodoo.core import odoo_web as web
from turbodoo.core.odoo_edit import EditRefused
from turbodoo.core.odoo_scaffold import ModuleSpec, module_files
from turbodoo.core.odoo_web import ComponentSpec, ControllerSpec
from turbodoo.services import rad

SERIES = ("19.0", "20.0")


def _module(series: str = "19.0", **changes) -> dict[str, str]:
    spec = ModuleSpec(**{"name": "library", "title": "Library", "series": series, "model": "library.book",
                         "author": "Tests", **changes})
    return {f.path.split("/", 1)[1]: f.text for f in module_files(spec)}


def _apply(files: dict[str, str], plan: edit.Plan) -> dict[str, str]:
    out = dict(files)
    for change in plan.changes:
        assert out.get(change.path) == change.before
        out[change.path] = change.after
    return out


def _only_added(before: str, after: str) -> bool:
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines(), autojunk=False)
    return all(tag in ("equal", "insert") for tag, *_ in matcher.get_opcodes())


# ------------------------------------------------------------ add a controller
@pytest.mark.parametrize("series", SERIES)
def test_a_controller_with_one_route(series: str):
    files = _module(series)
    spec = ControllerSpec("/library/book/<int:book_id>", methods=("GET",), readonly=True)
    plan = web.add_controller(files, "library", spec, series)
    assert [c.path for c in plan.changes] == ["__init__.py", "controllers/__init__.py", "controllers/main.py"]
    out = _apply(files, plan)
    assert out["__init__.py"] == "from . import models\nfrom . import controllers\n"
    assert out["controllers/__init__.py"] == "from . import main\n"
    tree = ast.parse(out["controllers/main.py"])
    cls = tree.body[-1]
    assert isinstance(cls, ast.ClassDef) and cls.name == "LibraryController"
    assert ast.unparse(cls.bases[0]) == "http.Controller"
    method = cls.body[0]
    assert method.name == "book" and [a.arg for a in method.args.args] == ["self", "book_id"]
    assert method.args.kwarg.arg == "kwargs"
    route = method.decorator_list[0]
    assert ast.unparse(route.func) == "http.route"
    assert ast.literal_eval(route.args[0]) == "/library/book/<int:book_id>"
    # what both series' route() takes: type http or jsonrpc, auth, methods and readonly
    assert {k.arg: ast.literal_eval(k.value) for k in route.keywords} == {
        "type": "http", "auth": "user", "methods": ["GET"], "readonly": True}
    assert "request.make_response(" in out["controllers/main.py"]
    assert plan == web.add_controller(files, "library", spec, series)  # the same plan for the same input


def test_a_jsonrpc_route_returns_a_dictionary_and_its_options_are_only_the_chosen_ones():
    spec = ControllerSpec("/library/api/count", name="api", function="count_books", type="jsonrpc", auth="public")
    text = web.controller_py("library", spec)
    assert "@http.route('/library/api/count', type='jsonrpc', auth='public')\n" in text
    assert "    def count_books(self, **kwargs):\n        return {'module': 'library'" in text
    assert "class LibraryApiController(http.Controller):" in text and "request" not in text
    assert web.function_name(ControllerSpec("/")) == "index"
    assert web.function_name(ControllerSpec("/library/my-books")) == "my_books"
    assert web.function_name(ControllerSpec("/library/2024")) == "route_2024"  # an identifier
    assert web.parse_methods("get, post post") == ("GET", "POST")


def test_imports_that_are_there_are_kept_and_another_controller_is_imported_once():
    files = _module("19.0")
    files = _apply(files, web.add_controller(files, "library", ControllerSpec("/library/a"), "19.0"))
    plan = web.add_controller(files, "library", ControllerSpec("/library/b", name="api"), "19.0")
    assert [c.path for c in plan.changes] == ["controllers/__init__.py", "controllers/api.py"]  # __init__ as it was
    assert _apply(files, plan)["controllers/__init__.py"] == "from . import main\nfrom . import api\n"
    # an __init__ that imports controllers its own way is not edited
    files["__init__.py"] = "from . import models, controllers\r\n"
    files.pop("controllers/__init__.py")
    files.pop("controllers/main.py")
    plan = web.add_controller(files, "library", ControllerSpec("/library/c"), "19.0")
    assert "__init__.py" not in [c.path for c in plan.changes]


@pytest.mark.parametrize("spec, why", [
    (ControllerSpec("library/books"), "starting with /"),
    (ControllerSpec("/library books"), "starting with /"),
    (ControllerSpec("/library/'x'"), "starting with /"),
    (ControllerSpec("/library/<int:id"), "converters"),
    (ControllerSpec("/x", name="Main"), "file name"),
    (ControllerSpec("/x", name="class"), "file name"),
    (ControllerSpec("/x", function="2go"), "method's name"),
    (ControllerSpec("/x", type="json"), "type"),
    (ControllerSpec("/x", auth="bearer"), "auth"),
    (ControllerSpec("/x", methods=("FETCH",)), "methods"),
    (ControllerSpec("/x/<self>"), "self or kwargs"),
])
def test_routes_that_cannot_be_written_are_refused(spec: ControllerSpec, why: str):
    with pytest.raises(EditRefused, match=why):
        web.add_controller(_module(), "library", spec, "19.0")


def test_a_controller_that_exists_or_a_route_that_is_served_is_refused():
    files = _module()
    files = _apply(files, web.add_controller(files, "library", ControllerSpec("/library/hello"), "19.0"))
    with pytest.raises(EditRefused, match="controllers/main.py already exists"):
        web.add_controller(files, "library", ControllerSpec("/library/other"), "19.0")
    with pytest.raises(EditRefused, match="already a route of controllers/main.py"):
        web.add_controller(files, "library", ControllerSpec("/library/hello", name="api"), "19.0")
    bad = dict(files, **{"__init__.py": "from . import (\n"})
    with pytest.raises(EditRefused, match="not valid Python"):
        web.add_controller(bad, "library", ControllerSpec("/library/x", name="x"), "19.0")
    with pytest.raises(EditRefused, match="not a literal"):
        web.add_controller(dict(files, **{"__manifest__.py": "dict(name='x')\n"}), "library",
                           ControllerSpec("/library/x", name="x"), "19.0")
    with pytest.raises(EditRefused, match="21.0"):
        web.add_controller(files, "library", ControllerSpec("/library/x", name="x"), "21.0")


# ------------------------------------------------------------ the manifest's assets
MANIFEST = """# kept
{
    'name': 'Library',
    'version': '19.0.1.0.0',
    'license': 'LGPL-3',  # kept too
}
"""


def test_assets_are_added_where_the_manifest_has_them_and_only_once():
    js = "library/static/src/a/a.js"
    # no assets: a new key
    text = edit.add_assets(MANIFEST, "web.assets_backend", [js])
    assert ast.literal_eval(text) == {**ast.literal_eval(MANIFEST), "assets": {"web.assets_backend": [js]}}
    assert _only_added(MANIFEST, text) and "# kept too" in text
    assert edit.add_assets(text, "web.assets_backend", [js]) == text  # idempotent
    # the bundle exists: appended at its end, one per line
    more = edit.add_assets(text, "web.assets_backend", ["library/static/src/b/b.xml"])
    assert ast.literal_eval(more)["assets"]["web.assets_backend"] == [js, "library/static/src/b/b.xml"]
    assert _only_added(text, more)
    # another bundle: a new key of the assets
    other = edit.add_assets(text, "web.assets_frontend", ["library/static/src/c.js"])
    assert ast.literal_eval(other)["assets"] == {"web.assets_backend": [js],
                                                 "web.assets_frontend": ["library/static/src/c.js"]}
    # inline lists and dictionaries stay inline
    inline = "{'name': 'x', 'assets': {'web.assets_backend': ['x/static/src/a.js']}}\n"
    after = edit.add_assets(inline, "web.assets_backend", ["x/static/src/b.js"])
    assert after == "{'name': 'x', 'assets': {'web.assets_backend': ['x/static/src/a.js', 'x/static/src/b.js']}}\n"
    empty = "{\n    'name': 'x',\n    'assets': {},\n}\n"
    assert ast.literal_eval(edit.add_assets(empty, "web.assets_backend", ["x/a.js"]))["assets"] == {
        "web.assets_backend": ["x/a.js"]}
    # an entry that already loads the file: nothing changes
    globbed = "{'name': 'x', 'assets': {'web.assets_backend': ['library/static/src/**/*', ('include', 'b')]}}\n"
    assert edit.add_assets(globbed, "web.assets_backend", [js]) == globbed
    assert edit.asset_covered(["/library/static/src/a/*.js"], js) == "/library/static/src/a/*.js"
    assert edit.asset_covered(["library/static/src/*.js"], js) is None  # * does not cross folders


@pytest.mark.parametrize("text, why", [
    ("{'name': 'x', 'assets': ASSETS}\n", "not a literal"),
    ("{'name': 'x', 'assets': ['a.js']}\n", "not a dictionary"),
    ("{'name': 'x', 'assets': {'web.assets_backend': ('a.js',)}}\n", "not a list"),
    ("{'name': 'x', 'assets': dict(a=1)}\n", "not a literal"),
])
def test_assets_that_are_not_a_literal_are_refused(text: str, why: str):
    with pytest.raises(EditRefused, match=why):
        edit.add_assets(text, "web.assets_backend", ["x/static/src/a.js"])


# ------------------------------------------------------------ add an OWL component
@pytest.mark.parametrize("series", SERIES)
def test_a_component_and_its_assets(series: str):
    files = _module(series)
    spec = ComponentSpec("book_card", folder="components/book_card", scss=True)
    plan = web.add_component(files, "library", spec, series)
    base = "static/src/components/book_card/book_card"
    assert [c.path for c in plan.changes] == ["__manifest__.py", f"{base}.js", f"{base}.scss", f"{base}.xml"]
    out = _apply(files, plan)
    assert edit.manifest_of(out["__manifest__.py"])["assets"] == {
        "web.assets_backend": [f"library/{base}.js", f"library/{base}.xml", f"library/{base}.scss"]}
    assert _only_added(files["__manifest__.py"], out["__manifest__.py"])
    js = out[f"{base}.js"]
    assert 'export class BookCard extends Component {' in js
    assert 'static template = "library.BookCard";' in js
    if series == "19.0":  # Owl 2: static props
        assert js.startswith('import { Component } from "@odoo/owl";\n') and "static props = {};" in js
    else:  # Owl 3: Odoo 20's compatibility layer throws on a static props
        assert js.startswith('import { Component, useProps } from "@odoo/owl";\n')
        assert "props = useProps({});" in js and "static props" not in js
    assert "registry" not in js
    root = ET.fromstring(out[f"{base}.xml"].encode())
    assert root.tag == "templates" and root[0].get("t-name") == "library.BookCard"
    assert out[f"{base}.scss"].startswith(".o_library_book_card {")
    assert plan == web.add_component(files, "library", spec, series)


@pytest.mark.parametrize("series, action_props", [
    ("19.0", '@web/webclient/actions/action_service'),
    ("20.0", '@web/webclient/actions/action_plugin'),
])
def test_a_client_action_is_registered_with_an_action_and_a_menu(series: str, action_props: str):
    files = _module(series)
    plan = web.add_component(files, "library", ComponentSpec("book_dashboard", action=True, title="Books"), series)
    out = _apply(files, plan)
    js = out["static/src/book_dashboard/book_dashboard.js"]
    assert f'import {{ standardActionServiceProps }} from "{action_props}";' in js
    assert js.endswith('registry.category("actions").add("library.book_dashboard", BookDashboard);\n')
    assert ("static props = { ...standardActionServiceProps };" if series == "19.0"
            else "props = useProps(standardActionServiceProps);") in js
    root = ET.fromstring(out["views/book_dashboard_action.xml"].encode())
    record = root.find("record")
    assert record.get("model") == "ir.actions.client"
    assert {f.get("name"): f.text for f in record.findall("field")} == {"name": "Books",
                                                                       "tag": "library.book_dashboard"}
    menu = root.find("menuitem")
    assert menu.attrib == {"id": "menu_book_dashboard", "name": "Books", "parent": "menu_root",
                           "action": "action_book_dashboard"}
    data = edit.manifest_of(out["__manifest__.py"])["data"]
    assert data.index("views/book_dashboard_action.xml") == data.index("views/library_book_views.xml") + 1


def test_a_module_without_a_menu_gets_a_top_level_one():
    files = _module("19.0", model="")
    plan = web.add_component(files, "library", ComponentSpec("board", action=True), "19.0")
    assert any("top-level" in n for n in plan.notes)
    assert "parent=" not in _apply(files, plan)["views/board_action.xml"]


def test_files_already_loaded_by_a_glob_leave_the_manifest_alone():
    files = _module("20.0")
    files["__manifest__.py"] = files["__manifest__.py"].replace(
        "}\n", "    'assets': {\n        'web.assets_backend': [\n            'library/static/src/**/*',\n"
               "        ],\n    },\n}\n")
    plan = web.add_component(files, "library", ComponentSpec("card"), "20.0")
    assert edit.MANIFEST not in [c.path for c in plan.changes]
    assert any("already loaded by 'library/static/src/**/*'" in n for n in plan.notes)


@pytest.mark.parametrize("spec, why", [
    (ComponentSpec("BookCard"), "lowercase"),
    (ComponentSpec("card", folder="../x"), "folder"),
    (ComponentSpec("card", folder="a//b"), "folder"),
    (ComponentSpec("card", bundle="assets"), "bundle"),
    (ComponentSpec("card", bundle="web.assets_frontend", action=True), "backend"),
    (ComponentSpec("card", title="a\nb"), "one line"),
])
def test_components_that_cannot_be_written_are_refused(spec: ComponentSpec, why: str):
    with pytest.raises(EditRefused, match=why):
        web.add_component(_module(), "library", spec, "19.0")


def test_a_component_whose_files_or_names_exist_is_refused():
    files = _module()
    files = _apply(files, web.add_component(files, "library", ComponentSpec("card", action=True), "19.0"))
    with pytest.raises(EditRefused, match="static/src/card/card.js already exists"):
        web.add_component(files, "library", ComponentSpec("card"), "19.0")
    with pytest.raises(EditRefused, match="template library.Card"):
        web.add_component(files, "library", ComponentSpec("card", folder="other"), "19.0")
    files["views/x.xml"] = '<odoo><record id="action_board" model="x"/></odoo>'
    with pytest.raises(EditRefused, match="action_board"):
        web.add_component(files, "library", ComponentSpec("board", action=True), "19.0")
    with pytest.raises(EditRefused, match="not a literal"):
        web.add_component(dict(files, **{"__manifest__.py": "{'assets': ASSETS}\n"}), "library",
                          ComponentSpec("board2"), "19.0")


# ------------------------------------------------------------ services
def _write(root: Path, files: dict[str, str]) -> Path:
    module = root / "library"
    for path, text in files.items():
        target = module / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())
    return module


def test_apply_writes_both_and_refuses_a_file_changed_since_the_preview(tmp_path: Path):
    module = _write(tmp_path, _module("20.0"))
    files = rad.read_module(module, static=True)
    plan = web.add_controller(files, "library", ControllerSpec("/library/hello"), "20.0")
    rad.apply(module, plan)
    assert rad.read_module(module, static=True) == _apply(files, plan)

    files = rad.read_module(module, static=True)
    plan = web.add_component(files, "library", ComponentSpec("card", scss=True), "20.0")
    rad.apply(module, plan)
    after = rad.read_module(module, static=True)
    assert after == _apply(files, plan) and "static/src/card/card.scss" in after
    assert "static/src/card/card.js" not in rad.read_module(module)  # static only when asked

    files = rad.read_module(module, static=True)
    plan = web.add_component(files, "library", ComponentSpec("board", action=True), "20.0")
    manifest = module / "__manifest__.py"
    manifest.write_text(manifest.read_text() + "# by hand\n")
    with pytest.raises(rad.StaleFile, match="__manifest__.py"):
        rad.apply(module, plan)
    assert not (module / "static/src/board").exists() and not (module / "views/board_action.xml").exists()


# ------------------------------------------------------------ the IDE
@pytest.mark.timeout(90)
async def test_add_controller_and_component_preview_apply_and_open(tmp_path: Path):
    from textual_vision.constants import Command

    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.rad import CM_APPLY, CM_RAD_BACK, ChangesDialog
    from turbodoo.tui.rad_web import CM_ADD_COMPONENT, CM_ADD_CONTROLLER, ComponentDialog, ControllerDialog

    module = _write(tmp_path.resolve(), _module("19.0"))
    app = TurbodooApp(module)

    def dialog_is(kind):
        return lambda: isinstance(getattr(app.screen, "dialog", None), kind) and app.screen.dialog.is_mounted

    async with app.run_test(size=(140, 44)) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None, what="the Explorer")
        tree = app.explorer().explorer_tree
        await wait_for(pilot, lambda: len(tree.root.children) > 1, what="the module's files")
        tree.focus()
        await pilot.press("down")
        await wait_for(pilot, lambda: tree.selected_path is not None, what="a file under the bar")
        offered = {i.command: i.disabled for i in app.extra_local_items(tree)}
        assert offered[CM_ADD_CONTROLLER] is False and offered[CM_ADD_COMPONENT] is False  # the local menu's
        app.run_command(CM_ADD_CONTROLLER)
        await wait_for(pilot, dialog_is(ControllerDialog), what="Add controller")
        dialog = app.screen.dialog
        assert Path(dialog.module_line.data).expanduser() == module
        assert dialog.route_line.data == "/library/hello"
        dialog.route_line.data = "no slash"
        dialog.end_modal(Command.OK)
        assert "starting with /" in str(dialog.hint.render())  # refused before any preview
        dialog.route_line.data = "/library/hello"
        dialog.type.value = 2  # jsonrpc
        dialog.end_modal(Command.OK)
        await wait_for(pilot, dialog_is(ChangesDialog), what="the preview")
        assert "type='jsonrpc'" in "\n".join(app.screen.dialog.view.rows_text())
        app.screen.dialog.end_modal(CM_RAD_BACK)  # Back: the dialog again, with what was typed
        await wait_for(pilot, dialog_is(ControllerDialog), what="the dialog again")
        assert app.screen.dialog.type.value == 2 and app.screen.dialog.route_line.data == "/library/hello"
        assert not (module / "controllers").exists()  # the preview writes nothing
        app.screen.dialog.end_modal(Command.OK)
        await wait_for(pilot, dialog_is(ChangesDialog), what="the preview again")
        app.screen.dialog.end_modal(CM_APPLY)
        await wait_for(pilot, lambda: any(w.path.name == "main.py" for w in app.editors()),
                       what="the controller opened")
        assert "from . import controllers" in (module / "__init__.py").read_text()

        app.run_command(CM_ADD_COMPONENT)
        await wait_for(pilot, dialog_is(ComponentDialog), what="Add OWL component")
        dialog = app.screen.dialog
        dialog.name_line.data = "book_dashboard"
        dialog.options.value = 2  # a client action
        dialog.end_modal(Command.OK)
        await wait_for(pilot, dialog_is(ChangesDialog), what="the component's preview")
        rows = "\n".join(app.screen.dialog.view.rows_text())
        assert "ir.actions.client" in rows and "'web.assets_backend': [" in rows
        app.screen.dialog.end_modal(CM_APPLY)
        await wait_for(pilot, lambda: any(w.path.name == "book_dashboard.js" for w in app.editors()),
                       what="the component opened")
        manifest = edit.manifest_of((module / "__manifest__.py").read_text())
        assert "views/book_dashboard_action.xml" in manifest["data"]
        assert manifest["assets"]["web.assets_backend"][0] == "library/static/src/book_dashboard/book_dashboard.js"
