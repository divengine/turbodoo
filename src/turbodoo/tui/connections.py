# SPDX-License-Identifier: GPL-3.0-or-later
"""Instances > Manage connections: the instances of the workspace and of the user, their routes, their
secrets, and a test of each route (#11).

1. ``ConnectionsDialog``: every instance with the scope it is defined in (workspace or global), its routes
   and whether this version has an adapter for each. Add, Edit, Remove, Test; Trust the workspace.
2. ``InstanceDialog``: its name, label and database, **where it is saved** (asked each time: the workspace
   travels with the folder, the global settings stay the user's), and its routes in order of preference.
   Test probes the routes as they are typed, before anything is saved.
3. ``RouteDialog``: one route: its kind and the settings of that kind, and its credential provider:
   ``session`` (asked when used, kept in memory for this run), ``os_store`` (the OS secure store, with the
   optional ``keyring`` package), ``env`` (a variable named here, for automation) or ``system`` (shell
   routes: the tool authenticates itself). **Secret...** enters the secret for ``session`` or ``os_store``.
4. ``SecretDialog``: the secret, in an input that shows only ``*``, never kept in an input history. It
   names the instance, the route, the endpoint, the database and the account, so a copied settings file
   cannot pass for a familiar server.

The settings are written by ``turbodoo.services.settings`` (validated, atomic) and never hold a secret;
the probes run through ``turbodoo.services.instances.Inspector``. A route whose kind has no adapter in
this version, or only a stand-in, says it is not functional.
"""

from __future__ import annotations

from pathlib import Path

from rich.segment import Segment
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.strip import Strip
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.cluster import CheckBoxes, Cluster, RadioButtons
from textual_vision.constants import Command
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from textual_vision.list_box import ListBox
from turboframe.ui.windows import WheelList

from turbodoo.core.instances import (
    DEFAULT_PROVIDER,
    CredentialProvider,
    InstanceDef,
    RouteDef,
    RouteKind,
    dump_instance,
    dump_route,
    parse_instance,
)
from turbodoo.core.workspace import SettingsScope
from turbodoo.i18n import _
from turbodoo.services import settings as store
from turbodoo.services.credentials import Secrets
from turbodoo.services.instances import ADAPTER_NOTES, Inspector, info_lines
from turbodoo.tui.dialogs import Dialog, MessageBox, confirm, information, shown_path

CM_CONNECTIONS = Command.USER + 410
(CM_CONN_ADD, CM_CONN_EDIT, CM_CONN_REMOVE, CM_CONN_TEST, CM_CONN_TRUST, CM_ROUTE_ADD, CM_ROUTE_EDIT,
 CM_ROUTE_REMOVE, CM_ROUTE_UP, CM_SECRET) = (Command.USER + n for n in range(411, 421))
CONNECTION_COMMANDS = {CM_CONNECTIONS}

KINDS = (RouteKind.JSON2, RouteKind.ODOO_SHELL, RouteKind.DOCKER_EXEC, RouteKind.SSH)
KIND_LABELS = (_("~J~SON-2 API"), _("odoo-bin ~s~hell"), _("~D~ocker"), _("SS~H~"))
HTTP_PROVIDERS = (CredentialProvider.SESSION, CredentialProvider.OS_STORE, CredentialProvider.ENV)
PROVIDER_LABELS = (_("this ~s~ession only"), _("~O~S secure store"), _("~e~nvironment variable"))
# The settings of each kind, in the order they are asked (core.instances.ROUTE_KEYS has them all).
FIELDS = {"url": _("URL (https://; http:// to this machine)"), "python": _("Python interpreter (optional)"),
          "odoo_bin": _("odoo-bin"), "config": _("Odoo configuration file (optional)"),
          "compose_file": _("Compose file (with a service)"), "service": _("Compose service"),
          "container": _("or a container name"), "host": _("Host"), "user": _("User on the host (optional)"),
          "port": _("Port (optional)")}
KIND_FIELDS = {RouteKind.JSON2: ("url",), RouteKind.ODOO_SHELL: ("python", "odoo_bin", "config"),
               RouteKind.DOCKER_EXEC: ("compose_file", "service", "container", "odoo_bin", "config"),
               RouteKind.SSH: ("host", "user", "port", "odoo_bin", "config")}


def _line(text: object = "", *, password: bool = False, size: int = 1024) -> InputLine:
    line = InputLine(max_len=size, password=password)
    line.data = "" if text is None else str(text)
    return line


class PickList(WheelList, ListBox):
    """A list whose bar tells its dialog what is under it."""

    DEFAULT_CSS = """
    PickList { background: $turbodoo-list-bg; height: 1fr; }
    PickList > .list-viewer--normal { color: $turbodoo-list-text; background: $turbodoo-list-bg; }
    PickList > .list-viewer--focused { color: $turbodoo-list-focused; background: $turbodoo-list-focused-bg; }
    """
    can_focus = True

    def __init__(self, items: list[str], on_focus=None) -> None:
        super().__init__(items)
        self._on_focus = on_focus

    def focus_item(self, item: int) -> None:
        super().focus_item(item)
        if self._on_focus is not None:
            self._on_focus(self.focused)

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        item = self.top_item + y
        style = self.get_component_rich_style("list-viewer--focused" if item == self.focused
                                              else "list-viewer--normal")
        text = (" " + self.get_text(item))[:width].ljust(width) if 0 <= item < self.range else " " * width
        return Strip([Segment(text, style)], width)

    def on_click(self, event: events.Click) -> None:
        if self._on_focus is not None:
            self._on_focus(self.focused)


class _Ends(Dialog):
    """A dialog whose own buttons end it with their command (the mixin then acts and opens it again)."""

    OWN: frozenset[int] = frozenset()

    def on_command_message(self, message) -> None:
        if message.command in self.OWN:
            message.stop()
            message.prevent_default()
            self.end_modal(message.command)


def route_line(route: RouteDef, adapter: str) -> str:
    credential = route.credential
    who = credential.account or credential.variable
    return (f"{route.name:<10} {route.kind.value:<12} {route.endpoint}  [{credential.provider.value}"
            + (f": {who}" if who else "") + "]" + _(ADAPTER_NOTES[adapter]))


class ConnectionsDialog(_Ends):
    """Every instance of this run, where it is defined, and its routes."""

    DEFAULT_CSS = """
    ConnectionsDialog { width: 100; height: 28; }
    ConnectionsDialog .cn-list { height: 9; }
    ConnectionsDialog .cn-detail { height: 1fr; background: $surface; color: $text; margin-top: 1; }
    """
    OWN = frozenset({CM_CONN_ADD, CM_CONN_EDIT, CM_CONN_REMOVE, CM_CONN_TEST, CM_CONN_TRUST})

    def __init__(self, inspector: Inspector, selected: int = 0, *, can_trust: bool) -> None:
        super().__init__(title=_("Manage connections"))
        ws = inspector.opened.workspace
        self.inspector = inspector
        self.names = list(ws.instances)
        rows = [f"{n:<16} {ws.defined_in[n].value:<10} {ws.instances[n].label or ''}" for n in self.names]
        self.list = PickList(rows or [_("(no instance yet: Add...)")], self.show)
        self.detail = Static("", classes="cn-detail", markup=False)
        self.selected = min(selected, max(0, len(self.names) - 1))
        self.can_trust = can_trust

    def compose_content(self) -> ComposeResult:
        where = self.inspector.opened.root
        yield Static(_("Workspace: {path}").format(path=shown_path(Path(where))) if where is not None else
                     _("No workspace open: instances are saved in your global settings."), classes="dlg-text",
                     markup=False)
        yield Label(_("~I~nstances"), link=self.list)
        with Vertical(classes="cn-list"):
            yield self.list
        yield self.detail
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~A~dd..."), CM_CONN_ADD, id="add")
            yield Button(_("~E~dit..."), CM_CONN_EDIT, is_default=True, id="edit")
            yield Button(_("~R~emove"), CM_CONN_REMOVE, id="remove")
            yield Button(_("~T~est"), CM_CONN_TEST, id="test")
            if self.can_trust:
                yield Button(_("Tr~u~st..."), CM_CONN_TRUST, id="trust")
            yield Button(_("~C~lose"), Command.CANCEL, id="close")

    def on_mount(self) -> None:
        if self.names:
            self.list.focus_item(self.selected)
        self.show(self.selected)
        self.call_after_refresh(self.list.focus)

    def show(self, index: int) -> None:
        if not 0 <= index < len(self.names):
            self.detail.update(_("A workspace can hold several Odoo instances; each one can be reached by "
                                 "several routes (the API, a shell, docker, ssh), each with its own credential."))
            return
        self.selected = index
        instance = self.inspector.opened.workspace.instances[self.names[index]]
        lines = [_("database: {name}").format(name=instance.database or _("(any: the server's only one)"))]
        lines += [route_line(r, self.inspector.adapter_state(r.kind)) for r in instance.routes] or [_("(no route)")]
        self.detail.update("\n".join(lines))

    @property
    def chosen(self) -> str | None:
        return self.names[self.selected] if 0 <= self.selected < len(self.names) else None


class InstanceDialog(_Ends):
    """One instance: name, label, database, where it is saved, and its routes. Save checks it all first."""

    DEFAULT_CSS = """
    InstanceDialog { width: 100; height: 25; }
    InstanceDialog .in-row { height: 1; }
    InstanceDialog .in-row Label { width: 24; }
    InstanceDialog InputLine { width: 1fr; }
    InstanceDialog .in-routes { height: 7; }
    InstanceDialog .dlg-hint { color: $text-muted; background: $surface; height: 3; margin-top: 1; }
    """
    OWN = frozenset({CM_ROUTE_ADD, CM_ROUTE_EDIT, CM_ROUTE_REMOVE, CM_ROUTE_UP, CM_CONN_TEST})

    def __init__(self, draft: dict, inspector: Inspector, *, has_workspace: bool, hint: str = "") -> None:
        super().__init__(title=_("Instance"))
        self.draft = draft
        self.inspector = inspector
        self.has_workspace = has_workspace
        self.name_line = _line(draft.get("name", ""), size=64)
        self.label_line = _line(draft.get("label") or "")
        self.database_line = _line(draft.get("database") or "", size=63)
        self.scope = RadioButtons([_("the ~w~orkspace (shared with the folder)"),
                                   _("my ~g~lobal settings (private)")], columns=2)
        self.scope.value = 1 if draft.get("scope", "workspace") == "workspace" and has_workspace else 2
        routes = [route_line(r, inspector.adapter_state(r.kind)) for r in self._routes()]
        self.routes = PickList(routes or [_("(no route: Add...)")], self._route_focused)
        self.route_index = min(draft.get("route_index", 0), max(0, len(routes) - 1))
        self.hint = Static(hint or _("Secrets are never saved here: each route names where its secret comes "
                                     "from."), classes="dlg-hint", markup=False)
        self.result: InstanceDef | None = None

    def _routes(self) -> list[RouteDef]:
        """The draft's routes as far as they read (a route is only ever added once it read)."""
        found = []
        for data in self.draft.get("routes", []):
            parsed = parse_instance("draft", {"database": "draft", "routes": [data]})
            if parsed.ok:
                found.append(parsed.value.routes[0])
        return found

    def compose_content(self) -> ComposeResult:
        for label, line in ((_("~N~ame (staging, prod-api)"), self.name_line), (_("~L~abel (optional)"), self.label_line),
                            (_("~D~atabase"), self.database_line)):
            with Horizontal(classes="in-row"):
                yield Label(label, link=line)
                yield line
        yield Label(_("Saved in"), link=self.scope)
        yield self.scope
        yield Label(_("~R~outes, the first one preferred (Add, Edit, Remove, Up act on them)"), link=self.routes)
        with Vertical(classes="in-routes"):
            yield self.routes
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~S~ave"), Command.OK, is_default=True, id="ok")
            yield Button(_("~A~dd..."), CM_ROUTE_ADD, id="route-add")
            yield Button(_("~E~dit..."), CM_ROUTE_EDIT, id="route-edit")
            yield Button(_("Re~m~ove"), CM_ROUTE_REMOVE, id="route-remove")
            yield Button(_("~U~p"), CM_ROUTE_UP, id="route-up")
            yield Button(_("~T~est"), CM_CONN_TEST, id="test")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        if self.draft.get("routes"):
            self.routes.focus_item(self.route_index)

    def _route_focused(self, index: int) -> None:
        self.route_index = index

    def collect(self) -> dict:
        """What was typed, into the draft (kept across the route dialogs)."""
        self.draft.update(name=self.name_line.data.strip(), label=self.label_line.data.strip() or None,
                          database=self.database_line.data.strip() or None,
                          scope="workspace" if self.scope.value & 1 else "global", route_index=self.route_index)
        return self.draft

    def definition(self) -> tuple[InstanceDef | None, list[str]]:
        draft = self.collect()
        data = {k: v for k, v in (("label", draft["label"]), ("database", draft["database"]),
                                  ("sources", draft.get("sources") or None), ("routes", draft.get("routes") or None))
                if v is not None}
        parsed = parse_instance(draft["name"], data)
        if not parsed.ok:
            return None, [p.message for p in parsed.problems]
        if draft["scope"] == "workspace" and not self.has_workspace:
            return None, [_("No workspace is open: save it in your global settings, or create a workspace "
                            "first (Instances > Workspace).")]
        return parsed.value, []

    def end_modal(self, command: Command) -> None:
        self.collect()  # whichever button ends it, the mixin gets what was typed
        super().end_modal(command)

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        result, problems = self.definition()
        if problems:
            self.hint.update("\n".join(problems))
            self.app.bell()
            return False
        self.result = result
        return True


class RouteDialog(_Ends):
    """One route: its kind, the settings of that kind, and where its secret comes from."""

    DEFAULT_CSS = """
    RouteDialog { width: 92; height: 32; }
    RouteDialog .rt-row { height: 1; }
    RouteDialog .rt-row Label { width: 40; }
    RouteDialog InputLine { width: 1fr; }
    RouteDialog .dlg-hint { color: $text-muted; background: $surface; height: 3; margin-top: 1; }
    """
    OWN = frozenset({CM_SECRET})

    def __init__(self, data: dict, database: str | None, taken: set[str]) -> None:
        super().__init__(title=_("Route"))
        self.database = database
        self.taken = taken
        self.name_line = _line(data.get("name", "api" if "api" not in taken else ""), size=64)
        kind = RouteKind(data.get("kind", "json2"))
        self.kind = RadioButtons(list(KIND_LABELS), columns=4)
        self.kind.value = 1 << KINDS.index(kind) if kind in KINDS else 1
        self.lines = {key: _line(data.get(key, "")) for key in FIELDS}
        self.rows: dict[str, Horizontal] = {}
        self.insecure = CheckBoxes([_("plain ~h~ttp:// to another machine: I accept that the secret is sent "
                                      "unencrypted")])
        self.insecure.value = 1 if data.get("insecure_http") else 0
        self.interactive = CheckBoxes([_("~I~nteractive Odoo shell: Instances > Odoo shell may open one through this "
                                         "route (it can change the database)")])
        self.interactive.value = 1 if data.get("interactive") else 0
        self.writes = CheckBoxes([_("~C~hanges: OQL may change records through this route, each change previewed "
                                    "and confirmed")])
        self.writes.value = 1 if data.get("writes") else 0
        credential = data.get("credential") or {}
        provider = CredentialProvider(credential.get("provider", DEFAULT_PROVIDER[kind].value))
        self.provider = RadioButtons(list(PROVIDER_LABELS), columns=3)
        self.provider.value = 1 << HTTP_PROVIDERS.index(provider) if provider in HTTP_PROVIDERS else 1
        self.account_line = _line(credential.get("account", ""))
        self.variable_line = _line(credential.get("variable", ""), size=128)
        self.system_note = Static(_("Credential: the program authenticates itself (docker permissions, your ssh "
                                    "agent and ssh configuration). Turbodoo holds no secret for this route."),
                                  classes="dlg-text", markup=False)
        self.hint = Static("", classes="dlg-hint", markup=False)
        self.result: dict | None = None

    def _row(self, key: str, label: str, line: InputLine) -> Horizontal:
        row = Horizontal(Label(label, link=line), line, classes="rt-row")
        self.rows[key] = row
        return row

    def compose_content(self) -> ComposeResult:
        yield self._row("name", _("~N~ame (api, shell)"), self.name_line)
        yield Label(_("~K~ind"), link=self.kind)
        yield self.kind
        for key, label in FIELDS.items():
            yield self._row(key, label, self.lines[key])
        yield self.insecure
        yield self.writes
        yield self.interactive
        yield self.system_note
        yield Label(_("Credential ~p~rovider"), link=self.provider)
        yield self.provider
        yield self._row("account", _("~A~ccount (the login, or a label)"), self.account_line)
        yield self._row("variable", _("En~v~ironment variable name"), self.variable_line)
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            yield Button(_("Se~c~ret..."), CM_SECRET, id="secret")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.show_fields()

    def kind_value(self) -> RouteKind:
        return KINDS[max(0, self.kind.value.bit_length() - 1)]

    def provider_value(self) -> CredentialProvider:
        if self.kind_value() not in (RouteKind.JSON2,):
            return CredentialProvider.SYSTEM
        return HTTP_PROVIDERS[max(0, self.provider.value.bit_length() - 1)]

    def show_fields(self) -> None:
        """Only the settings of the chosen kind and provider are shown."""
        kind = self.kind_value()
        shown = set(KIND_FIELDS[kind])
        for key in FIELDS:
            self.rows[key].display = key in shown
        http = kind is RouteKind.JSON2
        self.insecure.display = http
        self.writes.display = http
        self.interactive.display = not http
        self.provider.display = http
        self.system_note.display = not http
        provider = self.provider_value()
        self.rows["account"].display = http
        self.rows["variable"].display = provider is CredentialProvider.ENV
        notes = {CredentialProvider.SESSION: _("Asked when the route is first used, kept in memory until "
                                               "Turbodoo exits. Secret... enters it now."),
                 CredentialProvider.OS_STORE: _("Kept by your system's secure store (the keyring package). "
                                                "Secret... stores it."),
                 CredentialProvider.ENV: _("Read from that variable when the route is used: for automation. "
                                           "There is no default name."),
                 CredentialProvider.SYSTEM: ""}
        self.hint.update(notes[provider])

    def on_cluster_changed(self, message: Cluster.Changed) -> None:
        self.show_fields()

    def data(self) -> dict:
        kind = self.kind_value()
        data: dict[str, object] = {"name": self.name_line.data.strip(), "kind": kind.value}
        for key in KIND_FIELDS[kind]:
            value = self.lines[key].data.strip()
            if value:
                data[key] = int(value) if key == "port" and value.isdigit() else value
        if kind is RouteKind.JSON2 and self.insecure.value & 1:
            data["insecure_http"] = True
        if kind is RouteKind.JSON2 and self.writes.value & 1:
            data["writes"] = True  # OQL's changes (docs/architecture/oql.md, 6.1)
        if kind is not RouteKind.JSON2 and self.interactive.value & 1:
            data["interactive"] = True
        provider = self.provider_value()
        if provider is not DEFAULT_PROVIDER[kind] or self.account_line.data.strip():
            credential: dict[str, object] = {"provider": provider.value}
            if self.account_line.data.strip() and kind is RouteKind.JSON2:
                credential["account"] = self.account_line.data.strip()
            if provider is CredentialProvider.ENV:
                credential["variable"] = self.variable_line.data.strip()
            data["credential"] = credential
        return data

    def route(self) -> tuple[RouteDef | None, list[str]]:
        data = self.data()
        parsed = parse_instance("draft", {"database": self.database or "draft", "routes": [data]})
        if not parsed.ok:
            return None, [p.message for p in parsed.problems]
        if data["name"] in self.taken:
            return None, [_("another route of this instance is named {name}").format(name=data["name"])]
        return parsed.value.routes[0], []

    def valid(self, command: Command) -> bool:
        if command not in (Command.OK, CM_SECRET):
            return True
        route, problems = self.route()
        if problems:
            self.hint.update("\n".join(problems))
            self.app.bell()
            return False
        self.result = dump_route(route)
        return True


class SecretDialog(Dialog):
    """The secret of one route, typed without echo; never kept in a history."""

    DEFAULT_CSS = """
    SecretDialog { width: 76; height: 14; }
    SecretDialog InputLine { width: 1fr; }
    """

    def __init__(self, instance: InstanceDef, route: RouteDef, purpose: str) -> None:
        super().__init__(title=_("Secret"))
        self.line = _line(password=True)
        self.value: str | None = None
        who = route.credential.account or _("(no account given)")
        self.text = _("{purpose}\ninstance {instance} · route {route}\n{endpoint} · database {database} · "
                      "account {account}").format(purpose=purpose, instance=instance.name, route=route.name,
                                                 endpoint=route.endpoint, database=instance.database or "-",
                                                 account=who)

    def compose_content(self) -> ComposeResult:
        yield Static(self.text, classes="dlg-text", markup=False)
        yield Label(_("~A~PI key or password (not shown)"), link=self.line)
        yield self.line
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.line.focus)

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        self.value = self.line.data  # the widget goes with the dialog; the caller keeps it where it belongs
        return bool(self.value)


def results_box(title: str, lines: list[str]) -> MessageBox:
    return MessageBox(title, "\n".join(lines), [(_("O~K~"), Command.OK, "ok")], width=96)


class ConnectionsMixin:
    """Instances > Manage connections (mixed into the app)."""

    route_adapters = None  # a mapping of RouteKind to adapter replaces this version's adapters (tests)

    def _connections_init(self) -> None:
        self.secrets = Secrets()
        self._inspector: Inspector | None = None

    def inspector(self) -> Inspector | None:
        """The run's inspector, on the settings as last read; None when they could not be read."""
        opened = self.opened  # type: ignore[attr-defined]
        if opened is None:
            return None
        if self._inspector is None:
            self._inspector = Inspector(opened, self.secrets, adapters=self.route_adapters, ask=self.ask_secret)
        elif self._inspector.opened is not opened:
            self._inspector.reload(opened)
        return self._inspector

    async def ask_secret(self, instance: InstanceDef, route: RouteDef) -> str | None:
        """The ``session`` provider's prompt: nothing echoes, nothing is kept beyond this run."""
        dialog = SecretDialog(instance, route, _("Turbodoo needs the secret of this route (kept in memory "
                                                 "until it exits):"))
        if await self.run_dialog(dialog) != Command.OK:  # type: ignore[attr-defined]
            return None
        return dialog.value

    async def connections_command(self, command: int, info: object = None) -> None:
        if command == CM_CONNECTIONS:
            await self.manage_connections()

    async def manage_connections(self) -> None:
        selected = 0
        while True:
            self.load_workspace()  # type: ignore[attr-defined]
            inspector = self.inspector()
            if inspector is None:
                await self.show_workspace()  # type: ignore[attr-defined]  # the problems, and the way out
                return
            opened = inspector.opened
            dialog = ConnectionsDialog(inspector, selected, can_trust=opened.root is not None
                                       and not opened.workspace.trusted)
            answer = await self.run_dialog(dialog)  # type: ignore[attr-defined]
            selected, name = dialog.selected, dialog.chosen
            if answer == CM_CONN_ADD:
                await self.edit_instance(None)
            elif answer == CM_CONN_EDIT and name is not None:
                await self.edit_instance(name)
            elif answer == CM_CONN_REMOVE and name is not None:
                await self.remove_instance(name)
            elif answer == CM_CONN_TEST and name is not None:
                outcome = await inspector.info(name)
                lines = info_lines(outcome.value) if outcome.ok else [p.message for p in outcome.problems]
                await self.run_dialog(results_box(_("Test {name}").format(name=name), lines))  # type: ignore[attr-defined]
            elif answer == CM_CONN_TRUST and opened.root is not None:
                await self.trust_workspace(opened.root)  # type: ignore[attr-defined]
            elif answer in (Command.CANCEL, Command.OK):
                return

    async def remove_instance(self, name: str) -> None:
        opened = self.opened  # type: ignore[attr-defined]
        scope = opened.workspace.defined_in[name]
        question = confirm(_("Remove instance"), _("Remove {name} from your {scope} settings? Its secrets in the OS "
                                                   "store are kept.").format(name=name, scope=scope.value))
        if await self.run_dialog(question) != Command.YES:  # type: ignore[attr-defined]
            return
        try:
            store.remove_instance(opened, name, scope)
        except store.SettingsError as exc:
            await self.run_dialog(information(_("Remove instance"), str(exc)))  # type: ignore[attr-defined]
            return
        self.secrets.forget(opened.workspace.instances[name])
        self.notify(_("{name} removed").format(name=name), timeout=2)  # type: ignore[attr-defined]

    async def edit_instance(self, name: str | None) -> InstanceDef | None:
        """The instance dialog and its route dialogs, until Save or Cancel. Returns what was saved."""
        opened = self.opened  # type: ignore[attr-defined]
        if name is not None:
            instance = opened.workspace.instances[name]
            draft = {"name": name, **dump_instance(instance), "scope": opened.workspace.defined_in[name].value}
        else:
            draft = {"name": "", "routes": [], "scope": "workspace" if opened.root is not None else "global"}
        hint = ""
        while True:
            dialog = InstanceDialog(draft, self.inspector(), has_workspace=opened.root is not None, hint=hint)
            answer = await self.run_dialog(dialog)  # type: ignore[attr-defined]
            hint = ""
            routes: list[dict] = draft.setdefault("routes", [])
            index = draft.get("route_index", 0)
            if answer == Command.OK and dialog.result is not None:
                scope = SettingsScope.WORKSPACE if draft["scope"] == "workspace" else SettingsScope.GLOBAL
                try:
                    store.save_instance(opened, dialog.result, scope, previous=name)
                except store.SettingsError as exc:
                    hint = str(exc)
                    continue
                self.notify(_("{name} saved in your {scope} settings").format(  # type: ignore[attr-defined]
                    name=dialog.result.name, scope=scope.value), timeout=3)
                self.load_workspace()  # type: ignore[attr-defined]
                return dialog.result
            if answer == CM_ROUTE_ADD:
                route = await self.edit_route({}, draft, None)
                if route is not None:
                    routes.append(route)
                    draft["route_index"] = len(routes) - 1
            elif answer == CM_ROUTE_EDIT and 0 <= index < len(routes):
                route = await self.edit_route(routes[index], draft, index)
                if route is not None:
                    routes[index] = route
            elif answer == CM_ROUTE_REMOVE and 0 <= index < len(routes):
                del routes[index]
                draft["route_index"] = max(0, index - 1)
            elif answer == CM_ROUTE_UP and 0 < index < len(routes):
                routes[index - 1], routes[index] = routes[index], routes[index - 1]
                draft["route_index"] = index - 1
            elif answer == CM_CONN_TEST:
                instance, problems = dialog.definition()
                if instance is None:
                    hint = "\n".join(problems)
                    continue
                scope = SettingsScope.WORKSPACE if draft["scope"] == "workspace" else SettingsScope.GLOBAL
                info = await self.inspector().test(instance, scope)
                await self.run_dialog(results_box(_("Test {name}").format(name=instance.name),  # type: ignore[attr-defined]
                                                  info_lines(info)))
            elif answer == Command.CANCEL:
                return None

    async def edit_route(self, data: dict, draft: dict, index: int | None) -> dict | None:
        taken = {r.get("name") for i, r in enumerate(draft.get("routes", [])) if i != index}
        while True:
            dialog = RouteDialog(data, draft.get("database"), taken)
            answer = await self.run_dialog(dialog)  # type: ignore[attr-defined]
            if answer == Command.OK:
                return dialog.result
            if answer != CM_SECRET or dialog.result is None:
                return None
            data = dialog.result
            await self.enter_secret(draft, data)

    async def enter_secret(self, draft: dict, data: dict) -> None:
        """Secret...: a session secret is remembered for this run; an os_store one is stored now."""
        parsed = parse_instance(draft.get("name") or "draft", {"database": draft.get("database") or None,
                                                              "routes": [data]})
        if not parsed.ok:
            await self.run_dialog(information(_("Secret"), parsed.problems[0].message))  # type: ignore[attr-defined]
            return
        instance, route = parsed.value, parsed.value.routes[0]
        provider = route.credential.provider
        if provider not in (CredentialProvider.SESSION, CredentialProvider.OS_STORE):
            await self.run_dialog(information(_("Secret"), _(  # type: ignore[attr-defined]
                "This route's provider ({provider}) holds no secret for Turbodoo to enter.").format(
                provider=provider.value)))
            return
        if provider is CredentialProvider.OS_STORE:
            state = self.secrets.store_state()
            if not state.available:
                await self.run_dialog(information(_("Secret"), state.detail))  # type: ignore[attr-defined]
                return
        purpose = (_("Stored in your system's secure store, for this route only:") if provider is
                   CredentialProvider.OS_STORE else _("Kept in memory until Turbodoo exits, for this route only:"))
        dialog = SecretDialog(instance, route, purpose)
        if await self.run_dialog(dialog) != Command.OK or not dialog.value:  # type: ignore[attr-defined]
            return
        if provider is CredentialProvider.SESSION:
            self.secrets.remember(instance, route, dialog.value)
            self.notify(_("Secret kept for this session"), timeout=2)  # type: ignore[attr-defined]
            return
        problem = self.secrets.store(instance, route, dialog.value)
        if problem is not None:
            await self.run_dialog(information(_("Secret"), problem.message))  # type: ignore[attr-defined]
        else:
            self.notify(_("Secret stored in the OS store"), timeout=2)  # type: ignore[attr-defined]


