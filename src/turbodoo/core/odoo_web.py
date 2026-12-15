# SPDX-License-Identifier: GPL-3.0-or-later
"""Add a controller or an OWL component to an existing Odoo module, as ``odoo_edit`` plans: new files and
minimal, verified edits of the module's own.

Like ``odoo_edit``, everything works on texts (``files``: the module's files, path relative to the module ->
exact text) and returns a ``Plan``; the same spec and files give the same plan. Nothing touches the disk.

**Add controller**: ``controllers/<name>.py`` with an ``http.Controller`` and one route,
``controllers/__init__.py`` importing it and ``from . import controllers`` in the module's ``__init__.py``
(each import added once). What the route can say was read in both series' sources (19.0 ``odoo/http.py``,
20.0 ``odoo/http/routing_map.py``, ``def route``): the same ``@http.route(route, **routing)`` with ``type``
``'http'`` or ``'jsonrpc'`` (``'json'`` is a deprecated alias since 19.0 and warns; ``'json2'`` is Odoo's own
JSON-2 API), ``auth`` ``'user'``, ``'public'`` or ``'none'`` (``'bearer'`` needs a token scope in 20.0 and is
not offered), ``methods`` and ``readonly`` (a read-only replica cursor) in both. The generated file is the
same for both series.

**Add OWL component**: ``static/src/<folder>/<name>.js``, ``.xml`` (a QWeb ``<templates>`` with the
``t-name``) and optionally ``.scss``, each listed in the manifest's ``assets[bundle]`` unless an entry (a
path or a glob) already loads it (``odoo_edit.add_assets``). The component follows each series' addons:

- **19.0** (Owl 2): ``static template`` and ``static props``; a client action's props are
  ``standardActionServiceProps`` from ``@web/webclient/actions/action_service``.
- **20.0** (Owl 3): Odoo's compatibility layer throws on a ``static props`` ("Owl 3 ignores" it), so the props
  are ``props = useProps(...)``; ``standardActionServiceProps`` comes from ``action_plugin``.

As a client action it is also registered (``registry.category("actions").add(tag, Class)``) and gets an
``ir.actions.client`` record and a menu (under the module's top-level menu, when it has one) in
``views/<name>_action.xml``, listed in the manifest's data.
"""

from __future__ import annotations

import ast
import keyword
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from xml.sax.saxutils import escape, quoteattr

from turbodoo.core import odoo_edit as edit
from turbodoo.core import odoo_scaffold as gen
from turbodoo.core.odoo_edit import EditRefused, Plan

ROUTE_TYPES = ("http", "jsonrpc")
AUTHS = ("user", "public", "none")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
BUNDLES = ("web.assets_backend", "web.assets_frontend")
_IDENT = re.compile(r"[a-z][a-z0-9_]*\Z")
_ROUTE = re.compile(r"/[A-Za-z0-9_\-./<>:]*\Z")
_CONVERTER = re.compile(r"<(?:[a-z_]+(?:\([^)]*\))?:)?([A-Za-z_][A-Za-z0-9_]*)>")
_FOLDER = re.compile(r"[a-z0-9_]+(/[a-z0-9_]+)*\Z")
_BUNDLE = re.compile(r"[a-z0-9_]+(\.[a-z0-9_]+)+\Z")


@dataclass(frozen=True)
class ControllerSpec:
    route: str  # /library/books, or with converters: /library/book/<int:book_id>
    name: str = "main"  # controllers/<name>.py
    function: str = ""  # the method (empty: from the route's last word)
    type: str = "http"  # one of ROUTE_TYPES
    auth: str = "user"  # one of AUTHS
    methods: tuple[str, ...] = ()  # empty: Odoo's default (any method)
    readonly: bool = False  # readonly=True: a read-only replica's cursor (GET routes that write nothing)


@dataclass(frozen=True)
class ComponentSpec:
    name: str  # book_dashboard: the files' name; BookDashboard, the class
    folder: str = ""  # under static/src (empty: the name)
    bundle: str = BUNDLES[0]
    scss: bool = False
    action: bool = False  # a client action: registered, with an ir.actions.client record and a menu
    title: str = ""  # the action's and the menu's name (empty: from the name)


def _words(name: str) -> list[str]:
    return [w for w in re.split(r"[._/\-]", name) if w]


def camel(name: str) -> str:
    """``book_dashboard`` -> ``BookDashboard``."""
    return "".join(w.capitalize() for w in _words(name))


def _title(name: str) -> str:
    return " ".join(w.capitalize() for w in _words(name))


def _check_series(series: str) -> None:
    if series not in gen.SERIES:
        raise EditRefused(f"Odoo {series} is not one of {', '.join(gen.SERIES)}.")


def _check_module(files: Mapping[str, str], module: str) -> None:
    if edit.MANIFEST not in files:
        raise EditRefused(f"There is no {edit.MANIFEST}: not an Odoo module.")
    if problem := gen.module_problem(module):
        raise EditRefused(problem)
    edit.manifest_of(files[edit.MANIFEST])


def _new_file(files: Mapping[str, str], path: str) -> None:
    if path in files:
        raise EditRefused(f"{path} already exists: nothing is written over it.")


class _Changes(dict):
    def __init__(self, files: Mapping[str, str]) -> None:
        super().__init__()
        self.files = files

    def edit(self, path: str, after: str) -> None:
        before = self.files.get(path)
        if path in self:
            before = self[path][0]
        if after != before:
            self[path] = (before, after)
        else:
            self.pop(path, None)


# ------------------------------------------------------------ add a controller
def route_args(route: str) -> list[str]:
    """The arguments a route's converters pass (``/book/<int:book_id>`` -> ``['book_id']``), each once."""
    return list(dict.fromkeys(_CONVERTER.findall(route)))


def function_name(spec: ControllerSpec) -> str:
    """The method: the spec's, else the route's last plain word as an identifier (``index`` when none)."""
    if spec.function:
        return spec.function
    words = [w for w in spec.route.split("/") if w and "<" not in w]
    name = re.sub(r"[^a-z0-9_]", "_", words[-1].lower()).strip("_") if words else ""
    if not name or not name[0].isalpha() or keyword.iskeyword(name):
        name = "index" if not name else f"route_{name}"
    return name


def parse_methods(text: str) -> tuple[str, ...]:
    """HTTP methods separated by commas or spaces, upper case, each once."""
    return tuple(dict.fromkeys(m.upper() for m in re.split(r"[\s,]+", text.strip()) if m))


def controller_problem(spec: ControllerSpec) -> str | None:
    if not _IDENT.match(spec.name) or keyword.iskeyword(spec.name):
        return f"{spec.name!r}: the controller's file name is lowercase letters, digits and _ (main)."
    if not spec.route or not _ROUTE.match(spec.route) or "//" in spec.route:
        return (f"{spec.route!r}: a route is a path starting with / (/library/books, /library/book/<int:book_id>), "
                "without spaces or quotes.")
    if spec.route.count("<") != spec.route.count(">") or spec.route.count("<") != len(_CONVERTER.findall(spec.route)):
        return f"{spec.route!r}: its converters are written <name> or <converter:name>."
    function = function_name(spec)
    if not _IDENT.match(function) or keyword.iskeyword(function):
        return f"{function!r}: the method's name is lowercase letters, digits and _, starting with a letter."
    if spec.type not in ROUTE_TYPES:
        return f"{spec.type}: a route's type is one of {', '.join(ROUTE_TYPES)}."
    if spec.auth not in AUTHS:
        return f"{spec.auth}: auth is one of {', '.join(AUTHS)}."
    wrong = [m for m in spec.methods if m not in METHODS]
    if wrong:
        return f"{', '.join(wrong)}: the methods are among {', '.join(METHODS)}."
    if set(route_args(spec.route)) & {"self", "kwargs"}:
        return "A route argument cannot be named self or kwargs."
    return None


def _routes_of(text: str) -> set[str]:
    """The paths the ``route`` decorators of a Python file serve (string constants only)."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name != "route":
                continue
            values = [*decorator.args[:1], *(k.value for k in decorator.keywords if k.arg == "route")]
            for value in values:
                try:
                    paths = ast.literal_eval(value)
                except ValueError:
                    continue
                found.update([paths] if isinstance(paths, str) else [p for p in paths if isinstance(p, str)])
    return found


def controller_py(module: str, spec: ControllerSpec) -> str:
    """The controller's file: one class, one route; an ``http`` route answers plain text, a ``jsonrpc`` one
    a dictionary."""
    options = [repr(spec.route), f"type={spec.type!r}", f"auth={spec.auth!r}"]
    if spec.methods:
        options.append(f"methods=[{', '.join(repr(m) for m in spec.methods)}]")
    if spec.readonly:
        options.append("readonly=True")
    args = ", ".join(["self", *route_args(spec.route), "**kwargs"])
    function = function_name(spec)
    if spec.type == "http":
        imports = "from odoo import http\nfrom odoo.http import request\n"
        body = (f"        return request.make_response({f'{module}: {spec.route}'!r},\n"
                "                                     [('Content-Type', 'text/plain; charset=utf-8')])\n")
    else:
        imports = "from odoo import http\n"
        body = f"        return {{'module': {module!r}, 'route': {spec.route!r}}}\n"
    suffix = "" if spec.name == "main" else camel(spec.name)
    return (f"{imports}\n\n"
            f"class {camel(module)}{suffix}Controller(http.Controller):\n\n"
            f"    @http.route({', '.join(options)})\n"
            f"    def {function}({args}):\n"
            f"{body}")


def add_controller(files: Mapping[str, str], module: str, spec: ControllerSpec, series: str) -> Plan:
    """``controllers/<name>.py``, its import in ``controllers/__init__.py`` and ``from . import controllers`` in
    the module's ``__init__.py``. Refused when the file exists or a controller of the module serves the route."""
    _check_module(files, module)
    _check_series(series)
    if problem := controller_problem(spec):
        raise EditRefused(problem)
    path = f"controllers/{spec.name}.py"
    _new_file(files, path)
    served = [p for p in sorted(files) if p.startswith("controllers/") and p.endswith(".py")
              and spec.route in _routes_of(files[p])]
    if served:
        raise EditRefused(f"{spec.route} is already a route of {served[0]}.")
    changes = _Changes(files)
    changes.edit(path, controller_py(module, spec))
    changes.edit("controllers/__init__.py", edit.add_import(files.get("controllers/__init__.py", ""), spec.name))
    changes.edit("__init__.py", edit.add_import(files.get("__init__.py", ""), "controllers"))
    notes = []
    if spec.auth == "none":
        notes.append("auth='none': the route runs without a database user (request.env is not available).")
    if spec.type == "http" and spec.auth != "none" and set(spec.methods) & {"POST", "PUT", "PATCH", "DELETE"}:
        notes.append("An http route that accepts POST checks Odoo's CSRF token (csrf=False turns it off).")
    return edit._plan(dict(changes), notes)


# ------------------------------------------------------------ add an OWL component
def component_problem(spec: ComponentSpec) -> str | None:
    if not _IDENT.match(spec.name) or keyword.iskeyword(spec.name):
        return f"{spec.name!r}: the component's name is lowercase letters, digits and _ (book_dashboard)."
    if spec.folder and not _FOLDER.match(spec.folder):
        return f"{spec.folder!r}: the folder under static/src is lowercase words separated by / (components/books)."
    if not _BUNDLE.match(spec.bundle):
        return f"{spec.bundle!r}: an assets bundle is dotted lowercase words (web.assets_backend)."
    if spec.action and spec.bundle != BUNDLES[0]:
        return f"A client action runs in the backend: its bundle is {BUNDLES[0]}."
    if any(c in spec.title for c in "\r\n\0"):
        return "The title is one line."
    return None


def component_paths(module: str, spec: ComponentSpec) -> list[str]:
    """The component's files, relative to the module: the script, the template and (optionally) the style."""
    base = f"static/src/{spec.folder or spec.name}/{spec.name}"
    return [f"{base}.js", f"{base}.xml", *([f"{base}.scss"] if spec.scss else [])]


def template_name(module: str, spec: ComponentSpec) -> str:
    return f"{module}.{camel(spec.name)}"


def action_tag(module: str, spec: ComponentSpec) -> str:
    return f"{module}.{spec.name}"


def component_js(module: str, spec: ComponentSpec, series: str) -> str:
    owl3 = series != "19.0"
    owl = ["Component", *(["useProps"] if owl3 else [])]
    lines = [f'import {{ {", ".join(owl)} }} from "@odoo/owl";']
    if spec.action:
        place = "action_plugin" if owl3 else "action_service"
        lines += ['import { registry } from "@web/core/registry";',
                  f'import {{ standardActionServiceProps }} from "@web/webclient/actions/{place}";']
    schema = "standardActionServiceProps" if spec.action else "{}"
    props = f"props = useProps({schema});" if owl3 else \
        f"static props = {{ ...{schema} }};" if spec.action else "static props = {};"
    cls = camel(spec.name)
    lines += ["", f"export class {cls} extends Component {{",
              f'    static template = "{template_name(module, spec)}";',
              f"    {props}", "}"]
    if spec.action:
        lines += ["", f'registry.category("actions").add("{action_tag(module, spec)}", {cls});']
    return "\n".join(lines) + "\n"


def _css_class(module: str, spec: ComponentSpec) -> str:
    return f"o_{module}_{spec.name}"


def component_xml(module: str, spec: ComponentSpec) -> str:
    title = escape(spec.title.strip() or _title(spec.name))
    padding = " p-4" if spec.action else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<templates xml:space="preserve">

    <t t-name="{template_name(module, spec)}">
        <div class="{_css_class(module, spec)}{padding}">
            <h2>{title}</h2>
        </div>
    </t>

</templates>
"""


def component_scss(module: str, spec: ComponentSpec) -> str:
    return f".{_css_class(module, spec)} {{\n    min-height: 100%;\n}}\n"


def action_xml(module: str, spec: ComponentSpec, parent: str | None) -> str:
    title = spec.title.strip() or _title(spec.name)
    under = f" parent={quoteattr(parent)}" if parent else ""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <record id="action_{spec.name}" model="ir.actions.client">
        <field name="name">{escape(title)}</field>
        <field name="tag">{escape(action_tag(module, spec))}</field>
    </record>

    <menuitem id="menu_{spec.name}" name={quoteattr(title)}{under} action="action_{spec.name}"/>
</odoo>
"""


def _templates(files: Mapping[str, str]) -> set[str]:
    names: set[str] = set()
    for path, text in files.items():
        if path.startswith("static/") and path.endswith(".xml"):
            try:
                root = ET.fromstring(text.encode("utf-8"))
            except ET.ParseError:
                continue
            names.update(e.get("t-name") for e in root.iter() if e.get("t-name"))
    return names


def add_component(files: Mapping[str, str], module: str, spec: ComponentSpec, series: str) -> Plan:
    """The component's files and their assets entries; as a client action, also its action and menu file in
    the data. ``files`` must hold the module's ``static/`` files for the refusals of files and templates that
    exist."""
    _check_module(files, module)
    _check_series(series)
    if problem := component_problem(spec):
        raise EditRefused(problem)
    paths = component_paths(module, spec)
    for path in paths:
        _new_file(files, path)
    if template_name(module, spec) in _templates(files):
        raise EditRefused(f"The template {template_name(module, spec)} is already in the module's static files.")
    changes = _Changes(files)
    js, xml, *scss = paths
    changes.edit(js, component_js(module, spec, series))
    changes.edit(xml, component_xml(module, spec))
    if scss:
        changes.edit(scss[0], component_scss(module, spec))
    manifest = edit.add_assets(files[edit.MANIFEST], spec.bundle, [f"{module}/{p}" for p in paths])
    notes: list[str] = []
    loaded = edit.manifest_of(files[edit.MANIFEST]).get("assets", {}).get(spec.bundle, [])
    for path in paths:
        entry = edit.asset_covered(loaded if isinstance(loaded, list) else [], f"{module}/{path}")
        if entry is not None:
            notes.append(f"{path}: already loaded by {entry!r} in {spec.bundle}.")
    if spec.action:
        views = f"views/{spec.name}_action.xml"
        _new_file(files, views)
        taken = edit._xml_ids(files) & {f"action_{spec.name}", f"menu_{spec.name}"}
        if taken:
            raise EditRefused(f"The module already has the XML ids {', '.join(sorted(taken))}.")
        parent = edit.root_menu(files)
        with_data = edit.add_data(manifest, [views], series)
        if parent is None:
            notes.append(f"No top-level menu in the module: {spec.title.strip() or _title(spec.name)} is a "
                         "top-level menu of its own.")
        elif not _loaded_before(files, with_data, parent, views):
            notes.append(f"The menu {parent} is loaded after {views}: the new menu is a top-level one.")
            parent = None
        changes.edit(views, action_xml(module, spec, parent))
        manifest = with_data
    changes.edit(edit.MANIFEST, manifest)
    return edit._plan(dict(changes), notes)


def _loaded_before(files: Mapping[str, str], manifest: str, menu: str, views: str) -> bool:
    """Whether the data file that defines ``menu`` comes before ``views`` in the manifest's data."""
    data = [d for d in edit.manifest_of(manifest).get("data", []) if isinstance(d, str)]
    for index, path in enumerate(data):
        if path == views:
            return False
        text = files.get(path)
        if text is None or not path.endswith(".xml"):
            continue
        try:
            root = ET.fromstring(text.encode("utf-8"))
        except ET.ParseError:
            continue
        if any(e.get("id") == menu for e in root.iter("menuitem")):
            return True
    return False
