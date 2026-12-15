# SPDX-License-Identifier: GPL-3.0-or-later
"""Add controller and Add OWL component: their dialogs, then the RAD preview and Apply of ``turbodoo.tui.rad``.

What changes comes from ``turbodoo.core.odoo_web`` and is written by ``turbodoo.services.rad`` (only files
still as previewed); the preview is ``ChangesDialog``, and Apply, the editors' refresh and the Explorer's are
``RadMixin.rad_apply``.

1. ``ControllerDialog``: the module folder, the controller's file, the route and its options (type, auth,
   HTTP methods, read-only cursor).
   ``ComponentDialog``: the module folder, the component's name and folder under ``static/src``, the assets
   bundle, a style file, and whether it is a client action (with an action record and a menu).
2. ``ChangesDialog``: the diff. Apply writes; Back returns to the dialog with what was typed.
3. After Apply the controller (the component's script) opens in an editor.
"""

from __future__ import annotations

from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.cluster import CheckBoxes, RadioButtons
from textual_vision.constants import Command
from textual_vision.label import Label

from turbodoo.core import odoo_edit as edit
from turbodoo.core import odoo_scaffold as gen
from turbodoo.core import odoo_web as web
from turbodoo.i18n import _
from turbodoo.services import rad
from turbodoo.tui.dialogs import CM_BROWSE, browse_into, shown_path
from turbodoo.tui.rad import CM_APPLY, CM_RAD_BACK, ChangesDialog, _line, _RadDialog

CM_ADD_CONTROLLER = Command.USER + 339
CM_ADD_COMPONENT = Command.USER + 340


class _ModuleDialog(_RadDialog):
    """The module folder (Browse...) and the series when its manifest does not say; ``valid`` makes the plan."""

    def __init__(self, title: str, module: Path | None, base: Path, values: dict[str, str]) -> None:
        super().__init__(title=title)
        self.base = base
        self.module_line = _line(values.get("module", shown_path(module) if module else ""))
        self.series = RadioButtons([_("Odoo 1~9~"), _("Odoo ~2~0")], columns=2)
        self.series.value = 1 << gen.SERIES.index(values.get("series", gen.SERIES[0]))
        self.module: Path | None = None
        self.plan: edit.Plan | None = None

    def compose_module(self) -> ComposeResult:
        yield Label(_("~M~odule folder"), link=self.module_line)
        yield self.module_line
        yield Label(_("Odoo ~s~eries (when the manifest's version does not say)"), link=self.series)
        yield self.series

    def compose_buttons(self) -> ComposeResult:
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~P~review"), Command.OK, is_default=True, id="ok")
            yield Button(_("~B~rowse..."), CM_BROWSE, id="browse")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def series_value(self) -> str:
        return gen.SERIES[1] if self.series.value & 2 else gen.SERIES[0]

    def chosen_module(self) -> Path | None:
        text = self.module_line.data.strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return rad.module_of(path if path.is_absolute() else self.base / path)

    def on_command_message(self, message) -> None:
        if message.command == CM_BROWSE:
            message.stop()
            message.prevent_default()
            self.run_worker(browse_into(self, self.module_line, _("Module folder"), "*", self.base, folders=True),
                            exclusive=True)

    def make_plan(self, files: dict[str, str], module: str, series: str) -> edit.Plan:
        raise NotImplementedError

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        module = self.chosen_module()
        if module is None:
            return self.problem(_("Choose a module folder: one with a __manifest__.py."))
        try:
            files = rad.read_module(module, static=True)
            series = edit.series_of(files[edit.MANIFEST]) or self.series_value()
            plan = self.make_plan(files, module.name, series)
        except (rad.RadError, edit.EditRefused) as exc:
            return self.problem(str(exc))
        self.module, self.plan = module, plan
        return True


class ControllerDialog(_ModuleDialog):
    """A controller with one route."""

    DEFAULT_CSS = """
    ControllerDialog { width: 80; height: 32; }
    ControllerDialog InputLine { width: 1fr; }
    ControllerDialog .dlg-hint { color: $text-muted; background: $surface; height: 3; margin-top: 1; }
    """

    def __init__(self, module: Path | None, base: Path, values: dict[str, str] | None = None) -> None:
        v = values or {}
        super().__init__(_("Add controller"), module, base, v)
        default_route = f"/{module.name}/hello" if module is not None else ""
        self.name_line = _line(v.get("name", "main"))
        self.route_line = _line(v.get("route", default_route))
        self.function_line = _line(v.get("function", ""))
        self.type = RadioButtons(list(web.ROUTE_TYPES), columns=2)
        self.type.value = 1 << web.ROUTE_TYPES.index(v.get("type", web.ROUTE_TYPES[0]))
        self.auth = RadioButtons(list(web.AUTHS), columns=3)
        self.auth.value = 1 << web.AUTHS.index(v.get("auth", web.AUTHS[0]))
        self.methods_line = _line(v.get("methods", ""))
        self.readonly = CheckBoxes([_("R~e~ad-only cursor (readonly=True: a GET that writes nothing)")])
        self.readonly.value = 1 if v.get("readonly") == "1" else 0
        self.hint = Static(_("Type http answers what the method returns (text here); jsonrpc, JSON-RPC calls. "
                             "Nothing is written before the preview's Apply."), classes="dlg-hint", markup=False)

    def compose_content(self) -> ComposeResult:
        yield from self.compose_module()
        yield Label(_("Contr~o~ller file (NAME of controllers/NAME.py)"), link=self.name_line)
        yield self.name_line
        yield Label(_("~F~unction (empty: from the route)"), link=self.function_line)
        yield self.function_line
        yield Label(_("~R~oute (/library/books, /library/book/<int:book_id>)"), link=self.route_line)
        yield self.route_line
        yield Label(_("~T~ype"), link=self.type)
        yield self.type
        yield Label(_("~A~uth"), link=self.auth)
        yield self.auth
        yield Label(_("~H~TTP methods (GET, POST; empty: any)"), link=self.methods_line)
        yield self.methods_line
        yield self.readonly
        yield self.hint
        yield from self.compose_buttons()

    def values(self) -> dict[str, str]:
        return {"module": self.module_line.data, "series": self.series_value(), "name": self.name_line.data,
                "route": self.route_line.data, "function": self.function_line.data,
                "type": self.spec_type(), "auth": self.spec_auth(), "methods": self.methods_line.data,
                "readonly": "1" if self.readonly.value & 1 else "0"}

    def spec_type(self) -> str:
        return web.ROUTE_TYPES[max(0, self.type.value.bit_length() - 1)]

    def spec_auth(self) -> str:
        return web.AUTHS[max(0, self.auth.value.bit_length() - 1)]

    def make_plan(self, files: dict[str, str], module: str, series: str) -> edit.Plan:
        spec = web.ControllerSpec(route=self.route_line.data.strip(), name=self.name_line.data.strip(),
                                  function=self.function_line.data.strip(), type=self.spec_type(),
                                  auth=self.spec_auth(), methods=web.parse_methods(self.methods_line.data),
                                  readonly=bool(self.readonly.value & 1))
        return web.add_controller(files, module, spec, series)


class ComponentDialog(_ModuleDialog):
    """An OWL component: its script, template and style, and its assets; optionally a client action."""

    DEFAULT_CSS = """
    ComponentDialog { width: 80; height: 29; }
    ComponentDialog InputLine { width: 1fr; }
    ComponentDialog .dlg-hint { color: $text-muted; background: $surface; height: 3; margin-top: 1; }
    """

    def __init__(self, module: Path | None, base: Path, values: dict[str, str] | None = None) -> None:
        v = values or {}
        super().__init__(_("Add OWL component"), module, base, v)
        self.name_line = _line(v.get("name", ""))
        self.folder_line = _line(v.get("folder", ""))
        self.bundle_line = _line(v.get("bundle", web.BUNDLES[0]))
        self.title_line = _line(v.get("title", ""))
        self.options = CheckBoxes([_("Style file (.s~c~ss)"),
                                   _("Client ~a~ction: registered, with an ir.actions.client and a menu")])
        self.options.value = int(v.get("options", "0"))
        self.hint = Static(_("The files go in static/src/FOLDER/ and in the bundle's assets of the manifest. "
                             "Nothing is written before the preview's Apply."), classes="dlg-hint", markup=False)

    def compose_content(self) -> ComposeResult:
        yield from self.compose_module()
        yield Label(_("~N~ame (book_dashboard: the files; BookDashboard, the class)"), link=self.name_line)
        yield self.name_line
        yield Label(_("~F~older under static/src (empty: the name)"), link=self.folder_line)
        yield self.folder_line
        yield Label(_("Assets b~u~ndle"), link=self.bundle_line)
        yield self.bundle_line
        yield Label(_("~O~ptions"), link=self.options)
        yield self.options
        yield Label(_("~T~itle of the action and its menu (empty: from the name)"), link=self.title_line)
        yield self.title_line
        yield self.hint
        yield from self.compose_buttons()

    def values(self) -> dict[str, str]:
        return {"module": self.module_line.data, "series": self.series_value(), "name": self.name_line.data,
                "folder": self.folder_line.data, "bundle": self.bundle_line.data, "title": self.title_line.data,
                "options": str(self.options.value)}

    def make_plan(self, files: dict[str, str], module: str, series: str) -> edit.Plan:
        spec = web.ComponentSpec(name=self.name_line.data.strip(), folder=self.folder_line.data.strip().strip("/"),
                                 bundle=self.bundle_line.data.strip(), scss=bool(self.options.value & 1),
                                 action=bool(self.options.value & 2), title=self.title_line.data.strip())
        return web.add_component(files, module, spec, series)


class RadWebMixin:
    """Add controller, Add OWL component (mixed into the app, after ``RadMixin``)."""

    async def add_controller(self, place: Path | None = None) -> list[Path]:
        return await self._rad_web(ControllerDialog, _("Add controller"), place,
                                   lambda p: p.parent.name == "controllers" and p.name != "__init__.py")

    async def add_component(self, place: Path | None = None) -> list[Path]:
        return await self._rad_web(ComponentDialog, _("Add OWL component"), place, lambda p: p.suffix == ".js")

    async def _rad_web(self, kind, title: str, place: Path | None, opened) -> list[Path]:
        place = place or self.rad_place()  # type: ignore[attr-defined]
        module = rad.module_of(place) if place is not None else None
        values: dict[str, str] | None = None
        while True:
            dialog = kind(module, self.folder or Path.cwd(), values)  # type: ignore[attr-defined]
            if await self.run_dialog(dialog) != Command.OK or dialog.plan is None:  # type: ignore[attr-defined]
                return []
            values = dialog.values()
            module = dialog.module
            preview = ChangesDialog(_("{title}: preview").format(title=title), dialog.module, dialog.plan)
            answer = await self.run_dialog(preview)  # type: ignore[attr-defined]
            if answer == CM_RAD_BACK:
                continue
            if answer != CM_APPLY:
                return []
            written = await self.rad_apply(dialog.module, dialog.plan, title)  # type: ignore[attr-defined]
            for path in [p for p in written if opened(p)][:1]:
                await self.open_file(path)  # type: ignore[attr-defined]
            return written
