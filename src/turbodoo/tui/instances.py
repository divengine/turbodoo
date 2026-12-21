# SPDX-License-Identifier: GPL-3.0-or-later
"""Instances > Inspect instance: a window with what each route of an instance reaches, and its models (#6).

The window shows ``instance info`` (the version, the database and the user each route acts as, the
capabilities, whether the routes agree) and the first page of models (``ir.model``) through the first
route that can list them. Enter on a model shows its fields (``fields_get``); Enter on ``more...`` loads
the next page; Enter on ``..`` returns to the models. Everything runs through the app's ``Inspector``,
read-only, in a worker: the interface never waits for the network.
"""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.label import Label
from textual_vision.list_box import ListBox
from turboframe.ui.filter import Filtered, FilteredList
from turboframe.ui.windows import WheelList, _TVWindow

from turbodoo.i18n import _
from turbodoo.services.instances import info_lines
from turbodoo.tui.connections import PickList
from turbodoo.tui.dialogs import Dialog, information

CM_INSPECT = Command.USER + 430
INSTANCE_COMMANDS = {CM_INSPECT}
PAGE = 200


class PickDialog(Dialog):
    """Which instance to inspect (or, with its own title and button, which route opens an Odoo shell)."""

    DEFAULT_CSS = """
    PickDialog { width: 70; height: 16; }
    PickDialog .pk-list { height: 1fr; }
    """

    def __init__(self, names: list, rows: list[str], *, title: str | None = None, button: str | None = None,
                 label: str | None = None) -> None:
        super().__init__(title=title or _("Inspect instance"))
        self.button = button or _("~I~nspect")
        self.label = label or _("~I~nstance")
        self.names = names
        self.list = PickList(rows)
        self.chosen = None

    def compose_content(self) -> ComposeResult:
        yield Label(self.label, link=self.list)
        with Vertical(classes="pk-list"):
            yield self.list
        with Horizontal(classes="dlg-buttons"):
            yield Button(self.button, Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.list.focus)

    def on_list_viewer_item_selected(self, message) -> None:
        """Enter (or Space) on a row chooses it, as the default button would."""
        message.stop()
        if self.valid(Command.OK):
            self.end_modal(Command.OK)

    def valid(self, command: Command) -> bool:
        if command == Command.OK:
            index = self.list.focused
            self.chosen = self.names[index] if 0 <= index < len(self.names) else None
            return self.chosen is not None
        return True


class RowList(WheelList, FilteredList, ListBox):
    DEFAULT_CSS = """
    RowList { background: $panel; }
    RowList > .list-viewer--normal { color: $text; background: $panel; }
    RowList > .list-viewer--focused { color: $foreground; background: $background; }
    """
    can_focus = True

    def select_item(self, item: int) -> None:
        super().select_item(item)
        window = next((a for a in self.ancestors if isinstance(a, InstanceWindow)), None)
        if window is not None:
            window.activate(self.original(item))

    def on_click(self, event) -> None:
        if event.chain >= 2:
            self.select_item(self.focused)


class InstanceWindow(_TVWindow):
    """One instance: its routes' identity, then its models or one model's fields."""

    HINT = _("Enter: a model's fields, more..., or .. back · typing filters")
    DEFAULT_CSS = "InstanceWindow { width: 90; height: 24; }"

    def __init__(self, name: str, number: int = 0) -> None:
        super().__init__(_("Instance {name}").format(name=name), number=number)
        self.instance_name = name
        self.list = RowList([])
        self.head: list[str] = [_("Connecting...")]
        self.rows: list[tuple[str, tuple | None]] = []

    def compose_content(self) -> ComposeResult:
        yield Filtered(self.list)

    def texts(self) -> list[str]:
        return [text for text, _action in self.rows]

    def show(self, body: list[tuple[str, tuple | None]]) -> None:
        self.rows = [(line, None) for line in self.head] + [("", None)] + body
        self.list.set_list(self.texts())

    def load(self) -> None:
        self.run_worker(self._load(), exclusive=True, group="instance")

    def activate(self, index: int) -> None:
        if not 0 <= index < len(self.rows):
            return
        action = self.rows[index][1]
        if action is None:
            return
        if action[0] == "model":
            self.run_worker(self._fields(action[1], 0), exclusive=True, group="instance")
        elif action[0] == "more_models":
            self.run_worker(self._models(action[1], keep=True), exclusive=True, group="instance")
        elif action[0] == "more_fields":
            self.run_worker(self._fields(action[1], action[2], keep=True), exclusive=True, group="instance")
        elif action[0] == "back":
            self.run_worker(self._models(0), exclusive=True, group="instance")

    async def _load(self) -> None:
        inspector = self.app.inspector()  # type: ignore[attr-defined]
        if inspector is None:
            self.head = [_("The settings could not be read: Instances > Workspace.")]
            self.show([])
            return
        self.show([])
        outcome = await inspector.info(self.instance_name)
        self.head = info_lines(outcome.value) if outcome.ok else [p.message for p in outcome.problems]
        await self._models(0)

    def _body(self, keep: bool) -> list[tuple[str, tuple | None]]:
        """The rows after the head, without a trailing ``more...`` (kept when a next page is appended)."""
        start = len(self.head) + 1
        body = self.rows[start:] if keep else []
        return [row for row in body if not (row[1] and row[1][0].startswith("more"))]

    async def _models(self, offset: int, keep: bool = False) -> None:
        outcome = await self.app.inspector().models(self.instance_name, offset=offset, limit=PAGE)  # type: ignore[attr-defined]
        body = self._body(keep)
        if not outcome.ok:
            body += [(_("Models: {code}: {message}").format(code=p.code.value, message=p.message), None)
                     for p in outcome.problems]
            self.show(body)
            return
        listing = outcome.value
        if not keep:
            body.append((_("Models ({total}, as user {user} through route {route}):").format(
                total=listing.page.total, user=listing.user_id, route=listing.route), None))
        for row in listing.page.items:
            transient = _(" (transient)") if row.get("transient") else ""
            body.append((f"  {row.get('model')!s:<40} {row.get('name') or ''}{transient}", ("model", row.get("model"))))
        if listing.page.next_offset is not None:
            body.append((_("  more..."), ("more_models", listing.page.next_offset)))
        self.show(body)

    async def _fields(self, model: str, offset: int, keep: bool = False) -> None:
        outcome = await self.app.inspector().fields(self.instance_name, model, offset=offset, limit=PAGE)  # type: ignore[attr-defined]
        body = self._body(keep) if keep else [("..", ("back",))]
        if not outcome.ok:
            body += [(f"{p.code.value}: {p.message}", None) for p in outcome.problems]
            self.show(body)
            return
        listing = outcome.value
        if not keep:
            body.append((_("Fields of {model} ({total}):").format(model=model, total=listing.page.total), None))
        for row in listing.page.items:
            relation = f" → {row['relation']}" if row.get("relation") else ""
            stored = "" if row.get("store") else _(" (not stored)")
            body.append((f"  {row['name']:<32} {row.get('type')!s:<10}{relation}  {row.get('string') or ''}{stored}",
                         None))
        if listing.page.next_offset is not None:
            body.append((_("  more..."), ("more_fields", model, listing.page.next_offset)))
        self.show(body)


class InstancesMixin:
    """Instances > Inspect instance (mixed into the app)."""

    async def instances_command(self, command: int, info: object = None) -> None:
        if command == CM_INSPECT:
            await self.inspect_instance(info if isinstance(info, str) else None)

    async def inspect_instance(self, name: str | None = None) -> InstanceWindow | None:
        self.load_workspace()  # type: ignore[attr-defined]
        if self.inspector() is None:  # type: ignore[attr-defined]
            await self.show_workspace()  # type: ignore[attr-defined]
            return None
        workspace = self.opened.workspace  # type: ignore[attr-defined]
        if not workspace.instances:
            await self.run_dialog(information(_("Inspect instance"), _(  # type: ignore[attr-defined]
                "No instance is configured: Instances > Manage connections adds one.")))
            return None
        if name is None:
            names = list(workspace.instances)
            rows = [f"{n:<20} {workspace.defined_in[n].value:<10} {workspace.instances[n].label or ''}" for n in names]
            dialog = PickDialog(names, rows)
            if await self.run_dialog(dialog) != Command.OK or dialog.chosen is None:  # type: ignore[attr-defined]
                return None
            name = dialog.chosen
        window = InstanceWindow(name, number=self.free_number())  # type: ignore[attr-defined]
        self.insert_in_editor_area(window)  # type: ignore[attr-defined]
        self.call_after_refresh(window.list.focus)  # type: ignore[attr-defined]
        window.load()
        return window

