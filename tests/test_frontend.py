# SPDX-License-Identifier: GPL-3.0-or-later
"""Odoo frontend files (#17): their outlines, Odoo's references in them, and both in the IDE.

The parsers are checked on small synthetic texts; resolution and the IDE on
the demo addons of tests/fixtures/addons (library_web, and library_web_extra
that extends it), copied so that nothing writes into the repository.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from helpers import ROOT, wait_for
from turbodoo.core import webrefs
from turbodoo.core.pysymbols import walk
from turbodoo.core.websymbols import blank, css_outline, js_outline, outline_for, xml_outline
from turbodoo.services import webrefs as refs
from turbodoo.tui.app import TurbodooApp
from turbodoo.tui.editor import CodeEditor
from turbodoo.tui.frontend import DeclarationsWindow

FIXTURES = ROOT / "tests" / "fixtures" / "addons"
SIZE = (160, 44)


def labels(outline) -> list[str]:
    return ["  " * depth + f"{s.kind} {s.label}" for depth, s in walk(outline.symbols)]


@pytest.fixture
def addons(tmp_path) -> Path:
    root = tmp_path.resolve() / "addons"
    shutil.copytree(FIXTURES, root)
    return root


# ---------------------------------------------------------------- XML
XML = """<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <data noupdate="1">
        <record id="view_book_form" model="ir.ui.view">
            <field name="model">library.book</field>
            <field name="inherit_id" ref="base.view_form"/>
            <field name="arch" type="xml"><form><field name="name"/></form></field>
        </record>
        <record id="action_books" model="ir.actions.act_window">
            <field name="res_model">library.book</field>
        </record>
        <record id="tag_novel" model="library.tag"><field name="name">Novel</field></record>
    </data>
    <template id="card" inherit_id="web.layout" name="Card"><t t-call="web.x"/></template>
    <menuitem id="menu_root" name="Library">
        <menuitem id="menu_books" name="Books" action="action_books"/>
    </menuitem>
</odoo>
"""


def test_xml_outline_records_views_actions_templates_and_menus():
    outline = xml_outline(XML)
    assert outline.error is None
    assert labels(outline) == [
        "view view_book_form [library.book] (inherits base.view_form)",
        "action action_books [ir.actions.act_window] library.book",
        "record tag_novel [library.tag]",
        "template card (inherits web.layout)",
        'menu menu_root "Library"',
        '  menu menu_books "Books" → action_books',
    ]
    view = outline.symbols[0]
    assert (view.row, view.column, view.end_row) == (3, 20, 7)  # on the id's value, to the closing tag
    assert XML.splitlines()[3][view.column:view.column + len(view.name)] == "view_book_form"


def test_xml_outline_of_qweb_templates_and_a_syntax_error():
    qweb = ('<templates>\n  <t t-name="mod.Card" t-inherit="web.Card" t-inherit-mode="extension">\n'
            '    <div/>\n  </t>\n  <t t-name="mod.Line"><span/></t>\n</templates>\n')
    assert labels(xml_outline(qweb)) == ["template mod.Card (inherits web.Card, extension)", "template mod.Line"]
    broken = xml_outline("<odoo>\n<record id='a' model='x.y'/>\n<record id='b'\n")
    assert broken.error is not None and broken.error.startswith("line ")
    assert [s.name for s in broken.symbols] == ["a"]  # what came before the error is kept


# ---------------------------------------------------------------- JavaScript
JS = r"""/** @odoo-module **/
import { Component } from "@odoo/owl";
// class Commented extends Component {}
const text = "class InString extends Component {";
const re = /\{[^}]*\}/g;
export class Counter extends Component {
    static template = "mod.Counter";
    static props = ["value"];
    setup() {
        if (this.props.value) { this.n = 1 / 2; }
    }
    async increment(step = 1) {
        this.n += step;
    }
}
class Plain extends Base {}
export function helper(a, b) {
    return `${a}{${b}`;
}
const arrow = (x) => x * 2;
registry.category("fields").category("x").add("mod.counter", Counter);
patch(FormController.prototype, {
    setup() {},
});
"""


def test_js_outline_components_functions_registries_and_patches():
    outline = js_outline(JS)
    assert labels(outline) == [
        "component Counter [mod.Counter]",
        "  attribute static template = 'mod.Counter'",
        "  attribute static props = [\"value\"]",
        "  method setup()",
        "  method increment(step = 1) async",
        "class Plain (extends Base)",
        "function helper(a, b)",
        "function arrow(x)",
        "registry mod.counter [fields.x]",
        "patch FormController.prototype",
        "  method setup()",
    ]
    counter = outline.symbols[0]
    assert (counter.row, counter.end_row) == (5, 14)
    registry = outline.symbols[4]
    assert JS.splitlines()[registry.row][registry.column:].startswith("mod.counter")


def test_blank_keeps_offsets_and_hides_comments_strings_and_regexes():
    text = 'a = "x{"; // {\nb = /}/; c = d / e; /* { */ f = `{`;\n'
    clean = blank(text)
    assert len(clean) == len(text) and clean.count("\n") == 2
    assert "{" not in clean and "}" not in clean
    assert "d / e" in clean  # a division stays


# ---------------------------------------------------------------- CSS and SCSS
SCSS = """// a comment with { braces
$accent: #714B67;
@mixin card($radius: 4px) { border-radius: $radius; }
.o_card, .o_tile {
    color: $accent;
    &:hover { color: red; }
    .x-#{$accent} { margin: 0; }
}
@media (max-width: 768px) {
    .o_card { padding: 0; }
}
"""


def test_scss_outline_selectors_variables_and_at_rules():
    assert labels(css_outline(SCSS, scss=True)) == [
        "variable $accent #714B67",
        "mixin card ($radius: 4px)",
        "selector .o_card, .o_tile",
        "  selector &:hover",
        "  selector .x-#{$accent}",
        "at-rule @media (max-width: 768px)",
        "  selector .o_card",
    ]


def test_css_outline_custom_properties_and_url_with_slashes():
    css = ":root { --gap: 4px; }\n.a { background: url(http://example.com/x.png); }\n.b {}\n"
    assert labels(css_outline(css)) == ["selector :root", "  variable --gap 4px", "selector .a", "selector .b"]


def test_outline_for_chooses_by_suffix():
    assert outline_for("a.xml", XML).symbols and outline_for("a.js", JS).symbols
    assert outline_for("a.SCSS", SCSS).symbols and outline_for("a.py", "class A: pass\n").symbols
    assert outline_for("a.txt", "x") is None and outline_for("README", "x") is None


# ---------------------------------------------------------------- references under the cursor
def ref_at(name: str, text: str, marker: str, delta: int = 1):
    return webrefs.reference_at(name, text, text.index(marker) + delta)


def test_xml_references_under_the_cursor():
    assert ref_at("a.xml", XML, '"base.view_form"') == webrefs.Reference(
        "xmlid", "base.view_form", XML.index("base.view_form"), XML.index("base.view_form") + 14)
    assert ref_at("a.xml", XML, 'web.layout').value == "web.layout"
    assert ref_at("a.xml", XML, '"web.x"').kind == "qweb"
    assert ref_at("a.xml", XML, '"action_books"/>').value == "action_books"
    assert ref_at("a.xml", XML, '"view_book_form"') is None  # a declaration, not a reference
    assert ref_at("a.xml", XML, "library.book</field>") is None  # text, not a tag
    groups = '<field name="x" groups="base.group_user,!base.group_portal"/>'
    assert ref_at("a.xml", groups, "group_portal").value == "base.group_portal"
    assert ref_at("a.xml", '<field eval="[(4, ref(\'base.group_user\'))]"/>', "group_user").value == "base.group_user"
    assert ref_at("a.xml", '<t t-call="{{ name }}"/>', "name").kind == "dynamic"
    assert ref_at("a.xml", '<!-- <t t-call="web.x"/> -->', "web.x") is None


def test_js_template_reference():
    found = ref_at("a.js", JS, '"mod.Counter"')
    assert (found.kind, found.value) == ("qweb", "mod.Counter")
    assert ref_at("a.js", JS, '"@odoo/owl"') is None


MANIFEST = """{
    'name': 'X',
    'data': ['security/ir.model.access.csv', 'views/a.xml'],
    'assets': {
        'web.assets_backend': [
            'x/static/src/**/*.js',
            ('include', 'web._assets_helpers'),
            ('after', 'web/static/src/a.js', 'x/static/src/b.js'),
        ],
    },
}
"""


def test_manifest_references():
    assert ref_at("__manifest__.py", MANIFEST, "views/a.xml") == webrefs.Reference(
        "data", "views/a.xml", MANIFEST.index("views/a.xml"), MANIFEST.index("views/a.xml") + 11)
    assert ref_at("__manifest__.py", MANIFEST, "x/static/src/**").kind == "asset"
    assert ref_at("__manifest__.py", MANIFEST, "web._assets").kind == "bundle"
    assert ref_at("__manifest__.py", MANIFEST, "x/static/src/b.js").value == "x/static/src/b.js"
    assert ref_at("__manifest__.py", MANIFEST, "'X'") is None
    assert ref_at("__manifest__.py", "{'data': [", "data") is None  # a syntax error: nothing


def test_declarations_of_an_xml_file():
    found = webrefs.declarations(XML)
    assert [(d.kind, d.name, d.tag) for d in found] == [
        ("xmlid", "view_book_form", "record"), ("xmlid", "action_books", "record"),
        ("xmlid", "tag_novel", "record"), ("xmlid", "card", "template"), ("xmlid", "menu_root", "menuitem"),
        ("xmlid", "menu_books", "menuitem")]
    assert (found[3].row, XML.splitlines()[found[3].row][found[3].column:].startswith("card")) == (13, True)


# ---------------------------------------------------------------- resolution in the addons
def resolve(addons: Path, path: str, marker: str, delta: int = 1) -> refs.Resolution:
    file = addons / path
    text = file.read_text(encoding="utf-8")
    reference = webrefs.reference_at(file.name, text, text.index(marker) + delta)
    assert reference is not None, marker
    return refs.resolve(reference, file, refs.addon_roots(addons, file, []))


def place(target: refs.Target) -> str:
    line = target.path.read_text(encoding="utf-8").splitlines()[target.row]
    return line[target.column:target.column + target.length]


def test_resolution_of_xml_ids_and_templates_across_modules(addons):
    extra = "library_web_extra/views/library_book_views.xml"
    [view] = resolve(addons, extra, '"library_web.view_library_book_form"').targets
    assert view.path.name == "library_book_views.xml" and view.path.parent.parent.name == "library_web"
    assert place(view) == "view_library_book_form"
    [template] = resolve(addons, extra, 'inherit_id="library_web.book_page"', 13).targets
    assert place(template) == "book_page"
    [card] = resolve(addons, extra, '"library_web.book_card"').targets
    assert place(card) == "book_card"
    [menu] = resolve(addons, extra, '"library_web.menu_library_root"').targets
    assert place(menu) == "menu_library_root"
    [owl] = resolve(addons, "library_web_extra/static/src/xml/book_dashboard.xml", '"library_web.BookDashboard"').targets
    assert place(owl) == "library_web.BookDashboard" and owl.path.parent.name == "xml"
    [from_js] = resolve(addons, "library_web/static/src/js/book_dashboard.js", '"library_web.BookDashboard"').targets
    assert from_js == owl
    [local] = resolve(addons, "library_web/views/library_book_views.xml", 'ref="view_library_book_list"', 6).targets
    assert place(local) == "view_library_book_list"  # a bare id is the file's own module's


def test_what_cannot_be_resolved_is_said_not_guessed(addons):
    views = "library_web/views/library_book_views.xml"
    missing = resolve(addons, views, '"base.view_partner_form"')
    assert not missing.targets and "Module base" in missing.message
    file = addons / views
    text = file.read_text(encoding="utf-8").replace('ref="view_library_book_list"', 'ref="view_nowhere"')
    file.write_text(text, encoding="utf-8")
    undeclared = resolve(addons, views, '"view_nowhere"')
    assert not undeclared.targets and "view_nowhere is not declared in library_web" in undeclared.message
    bundle = resolve(addons, "library_web/__manifest__.py", "web._assets_helpers")
    assert not bundle.targets and "bundle" in bundle.message


def test_resolution_of_manifest_files_and_asset_globs(addons):
    manifest = "library_web/__manifest__.py"
    [data] = resolve(addons, manifest, "views/library_templates.xml").targets
    assert data.path == addons / "library_web" / "views" / "library_templates.xml"
    [scss] = resolve(addons, manifest, "library_web/static/src/scss").targets
    assert scss.path.name == "library.scss"
    [js] = resolve(addons, manifest, "library_web/static/src/js/*.js").targets
    assert js.path.name == "book_dashboard.js"
    every = resolve(addons, "library_web_extra/__manifest__.py", "library_web_extra/static/src/**/*").targets
    assert sorted(t.path.name for t in every) == ["book_dashboard.xml", "book_dashboard_patch.js"]
    escape = webrefs.Reference("data", "../library_web_extra/__init__.py", 0, 0)
    assert not refs.resolve(escape, addons / manifest, [addons]).targets  # never outside the module


def test_modules_are_found_in_the_configured_roots(tmp_path, addons):
    elsewhere = tmp_path / "project"
    (elsewhere / "my_module").mkdir(parents=True)
    (elsewhere / "my_module" / "__manifest__.py").write_text("{'name': 'M'}\n", encoding="utf-8")
    view = elsewhere / "my_module" / "views.xml"
    view.write_text('<odoo><record id="x" model="ir.ui.view">'
                    '<field name="inherit_id" ref="library_web.view_library_book_form"/></record></odoo>',
                    encoding="utf-8")
    reference = webrefs.reference_at("views.xml", view.read_text(), view.read_text().index("library_web.") + 1)
    assert not refs.resolve(reference, view, refs.addon_roots(elsewhere, view, [])).targets
    [found] = refs.resolve(reference, view, refs.addon_roots(elsewhere, view, [addons])).targets
    assert found.path.parent.parent.name == "library_web"


# ---------------------------------------------------------------- highlighting
def kinds(path: str, text: str) -> dict[str, set[str]]:
    editor = CodeEditor(text, path=Path(path))
    editor._build_highlight_map()
    out: dict[str, set[str]] = {}
    for row, spans in editor._highlights.items():
        line = text.split("\n")[row].encode()
        for a, b, kind in spans:
            out.setdefault(line[a:b if b is not None else len(line)].decode(), set()).add(kind)
    return out


def test_qweb_directives_and_scss_are_highlighted():
    xml = kinds("a.xml", '<odoo><template id="x"><t t-if="a" class="c"/></template></odoo>')
    assert xml["t-if"] == {"keyword"} and xml["t"] == {"keyword"} and xml["class"] == {"property"}
    assert xml["template"] == {"tag"}
    html = kinds("a.html", '<div t-foreach="rows" class="c"/>')
    assert html["t-foreach"] == {"keyword"} and html["class"] == {"tag.attribute"}
    scss = kinds("a.scss", "$gap: 4px;\n.a { margin: $gap; }\n")
    assert scss["$gap"] == {"variable"}
    assert not any("error" in k for k in scss.values())  # valid SCSS is not painted as an error
    assert CodeEditor("", path=Path("a.scss")).language == "scss"
    assert CodeEditor("", path=Path("a.js")).language == "javascript"


# ---------------------------------------------------------------- the IDE
def notes(app) -> list[str]:
    return [n.message for n in app._notifications]


async def put_cursor(pilot, window, marker: str, delta: int = 1) -> None:
    text = window.editor.text
    window.editor.move_cursor(window.editor.document.get_location_from_index(text.index(marker) + delta))
    window.editor.focus()
    await pilot.pause()


async def test_ide_outlines_xml_and_js_and_f12_follows_inherit_id_and_template(addons):
    app = TurbodooApp(addons)
    extra_views = addons / "library_web_extra" / "views" / "library_book_views.xml"
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.explorer() is not None and app.outline() is not None, what="the desktop")
        window = await app.open_file(extra_views)
        outline = app.outline()
        await wait_for(pilot, lambda: outline.source is window, what="the outline of the XML file")
        assert outline.lines[0] == ("V view_library_book_form_extra [library.book] "
                                    "(inherits library_web.view_library_book_form)")
        assert "T book_page_extra (inherits library_web.book_page)" in outline.lines
        assert window.editor.language == "xml"

        await put_cursor(pilot, window, '"library_web.view_library_book_form"')
        await pilot.press("f12")
        base_views = addons / "library_web" / "views" / "library_book_views.xml"
        await wait_for(pilot, lambda: app.active_editor() is not None and app.active_editor().path == base_views,
                       what="the inherited view's file")
        target = app.active_editor()
        assert target.editor.selected_text == "view_library_book_form"
        assert target.editor.cursor_location[0] == 13

        await put_cursor(pilot, target, '"base.view_partner_form"')
        await pilot.press("f12")
        await wait_for(pilot, lambda: any("Module base" in m for m in notes(app)), what="the message")
        assert app.active_editor() is target  # no guess: it stays

        await pilot.press("alt+left")  # back to where the jump started
        await wait_for(pilot, lambda: app.active_editor().path == extra_views, what="going back")

        js = await app.open_file(addons / "library_web" / "static" / "src" / "js" / "book_dashboard.js")
        await wait_for(pilot, lambda: outline.source is js, what="the outline of the JS file")
        assert outline.lines[0] == "O BookDashboard [library_web.BookDashboard]"
        assert "+ library_web.book_dashboard [actions]" in outline.lines
        await put_cursor(pilot, js, '"library_web.BookDashboard"')
        await pilot.press("f12")
        qweb = addons / "library_web" / "static" / "src" / "xml" / "book_dashboard.xml"
        await wait_for(pilot, lambda: app.active_editor().path == qweb, what="the component's template")
        assert app.active_editor().editor.selected_text == "library_web.BookDashboard"


async def test_ide_manifest_glob_lists_the_files_and_scss_saves(addons):
    manifest = addons / "library_web_extra" / "__manifest__.py"
    app = TurbodooApp(manifest)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: app.editors(), what="the manifest")
        window = app.editor_for(manifest)
        await put_cursor(pilot, window, "library_web_extra/static/src/**")
        await pilot.press("f12")
        await wait_for(pilot, lambda: any(isinstance(w, DeclarationsWindow) for w in app.windows()),
                       what="the list of files")
        listed = next(w for w in app.windows() if isinstance(w, DeclarationsWindow))
        assert listed.items[0].text.endswith("2 places")
        assert sorted(Path(i.path).name for i in listed.items[1:]) == ["book_dashboard.xml", "book_dashboard_patch.js"]

        scss_path = addons / "library_web" / "static" / "src" / "scss" / "library.scss"
        scss = await app.open_file(scss_path)
        assert scss.editor.language == "scss"
        await wait_for(pilot, lambda: app.outline().source is scss, what="the outline of the SCSS file")
        assert app.outline().lines[0] == "$ $library-accent #714B67"
        scss.editor.insert("$library-extra: 1px;\n", (0, 0))
        await pilot.press("ctrl+s")
        await wait_for(pilot, lambda: not scss.dirty, what="the save")
        assert scss_path.read_text(encoding="utf-8").startswith("$library-extra: 1px;\n// SPDX")
