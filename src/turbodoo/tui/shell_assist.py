# SPDX-License-Identifier: GPL-3.0-or-later
"""The Odoo shell's assistant, first step (docs/architecture/shell-assistant.md): Edit > Insert model or field...
and Edit > Complete (Ctrl+Space) on an Odoo shell window open a picker of models and fields that writes a name, a
path, ``env['model']``, a model's name or a selection's value at the shell's prompt, without a line break.

- ``ShellCatalog``: what one shell window's picker reads, kept while the window lives: the instance's models and
  fields through its JSON-2 route (``turbodoo.services.livemodels``), or the open folder's addons
  (``turbodoo.services.models``). Fields are read one model at a time, when the picker opens it.
- ``AssistDialog``: models, then fields; Enter on a relation goes into its comodel, Enter on a selection lists its
  values, Backspace on an empty filter goes back one step. The buttons say what is written.
- ``ShellAssistMixin.insert_in_shell``: the picker on the active shell, then the text through the console's paste
  (``send_paste``): it lands at the prompt and nothing runs, since nothing presses Enter.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.label import Label
from textual_vision.list_box import ListBox
from turboframe.ui.filter import Filtered, FilteredList
from turboframe.ui.windows import WheelList

from turbodoo.core.livemodels import LiveIndex, Status
from turbodoo.core.models import ModelIndex
from turbodoo.core.shellpicks import (
    Insert,
    NotWritable,
    PickField,
    PickModel,
    folder_fields,
    folder_models,
    insertion,
    live_fields,
    live_models,
)
from turbodoo.i18n import _
from turbodoo.services.livemodels import json2_instances, read_fields, read_index
from turbodoo.services.models import scan_models
from turbodoo.tui.dialogs import Dialog, information

CM_INSERT_NAME = Command.USER + 460      # Edit > Insert model or field... (the app's command)
CM_WRITE_NAME, CM_WRITE_PATH, CM_WRITE_MODEL, CM_WRITE_MODEL_NAME, CM_WRITE_VALUE, CM_SOURCE = (
    Command.USER + n for n in range(461, 467))
WRITES = {CM_WRITE_NAME: Insert.NAME, CM_WRITE_PATH: Insert.PATH, CM_WRITE_MODEL: Insert.MODEL,
          CM_WRITE_MODEL_NAME: Insert.MODEL_NAME, CM_WRITE_VALUE: Insert.VALUE}
INSTANCE, FOLDER = "instance", "folder"


class ShellCatalog:
    """The models and fields one shell's picker shows, from its instance (``instance``, when it has a JSON-2
    route) and from the open folder (``root``). What is read stays until ``reset``."""

    def __init__(self, app, root: Path | None, instance: str | None) -> None:
        self.app = app
        self.root = root
        self.instance = instance
        self._index: ModelIndex | None = None
        self._live: LiveIndex | None = None
        self._fields: dict[tuple[str, str], list[PickField] | str] = {}

    def sources(self) -> list[str]:
        """``INSTANCE`` when the shell's instance has a JSON-2 route, then ``FOLDER`` when a folder is open."""
        found = []
        inspector = self.app.inspector() if self.instance and hasattr(self.app, "inspector") else None
        if inspector is not None and self.instance in json2_instances(inspector):
            found.append(INSTANCE)
        if self.root is not None:
            found.append(FOLDER)
        return found

    def label(self, source: str) -> str:
        if source == INSTANCE:
            return _("instance {name} (JSON-2)").format(name=self.instance)
        return _("folder {name} (source)").format(name=self.root.name if self.root else "")

    def reset(self) -> None:
        self._index, self._live, self._fields = None, None, {}

    def _busy(self, label: str):
        busy = getattr(self.app, "busy", None)
        if busy is None:
            import contextlib

            return contextlib.nullcontext()
        return busy(label)

    async def models(self, source: str) -> list[PickModel] | str:
        """The models, or what says why there are none."""
        if source == INSTANCE:
            if self._live is None:
                inspector = self.app.inspector()
                if inspector is None:
                    return _("The settings could not be read: Instances > Workspace.")
                with self._busy(_("Reading the models of {name}").format(name=self.instance)):
                    outcome = await read_index(inspector, self.instance)
                if not outcome.ok:
                    problem = outcome.problems[0]
                    return f"{problem.code.value}: {problem.message}"
                self._live = outcome.value
            return live_models(self._live) or _("The instance listed no model to this route's user.")
        if self.root is None:
            return _("No folder is open.")
        if self._index is None:
            with self._busy(_("Reading the models")):
                scan = await asyncio.to_thread(scan_models, self.root)
            self._index = scan.index
        return folder_models(self._index) or _("The folder's addons declare no model.")

    async def fields(self, source: str, model: str) -> list[PickField] | str:
        """One model's fields, or what says why there are none."""
        key = (source, model)
        if key not in self._fields:
            self._fields[key] = await self._read_fields(source, model)
        return self._fields[key]

    async def _read_fields(self, source: str, model: str) -> list[PickField] | str:
        if source == INSTANCE:
            inspector = self.app.inspector()
            if inspector is None:
                return _("The settings could not be read: Instances > Workspace.")
            with self._busy(_("Reading the fields of {model}").format(model=model)):
                found = await read_fields(inspector, self.instance, model)
            if found.status is Status.LOADED:
                return live_fields(found)
            if found.status is Status.DENIED:
                return _("The instance would not tell this route's user the fields of {model}.").format(model=model)
            if found.status is Status.MISSING:
                return _("The instance has no model {model}.").format(model=model)
            return found.message or _("The fields could not be read.")
        if self._index is None:
            await self.models(FOLDER)
        rows = folder_fields(self._index, model) if self._index is not None else None
        if rows is None:
            return _("No addon of the folder defines {model}.").format(model=model)
        return rows


class AssistList(WheelList, FilteredList, ListBox):
    """The picker's rows: type to filter; Backspace on an empty filter goes back one step."""

    DEFAULT_CSS = """
    AssistList { background: $turbodoo-list-bg; height: 1fr; }
    AssistList > .list-viewer--normal { color: $turbodoo-list-text; background: $turbodoo-list-bg; }
    AssistList > .list-viewer--focused { color: $turbodoo-list-focused; background: $turbodoo-list-focused-bg; }
    """
    can_focus = True

    def __init__(self, dialog: AssistDialog) -> None:
        super().__init__([])
        self.dialog = dialog

    def focus_item(self, item: int) -> None:
        super().focus_item(item)
        self.dialog.show_details()

    def filter_changed(self) -> None:
        super().filter_changed()
        self.dialog.show_details()

    def tv_handle_key(self, event: events.Key) -> bool:
        if event.key == "backspace" and not self.filter_text:
            event.stop()
            event.prevent_default()
            self.dialog.back()
            return True
        return super().tv_handle_key(event)

    def on_click(self, event) -> None:
        if event.chain >= 2:
            self.select_item(self.focused)


class AssistDialog(Dialog):
    """Models, then fields (and a selection's values); the buttons write. ``text`` is what is to be written once
    the dialog ends with one of ``WRITES``."""

    DEFAULT_CSS = """
    AssistDialog { width: 100; height: 26; }
    AssistDialog .sa-list { height: 1fr; }
    AssistDialog .sa-line { height: 1; width: 1fr; padding: 0 1; }
    AssistDialog .sa-details { height: 2; width: 1fr; padding: 0 1; }
    """
    OWN = (*WRITES, CM_SOURCE)

    def __init__(self, catalog: ShellCatalog, sources: list[str]) -> None:
        super().__init__(title=_("Insert model or field"))
        self.catalog = catalog
        self.sources = sources
        self.source = sources[0]
        self.model: str | None = None              # the first model chosen
        self.steps: list[tuple[str, str]] = []     # (field, the model it belongs to) walked from ``model``
        self.values_of: PickField | None = None    # a selection whose values are listed
        self.models: list[PickModel] = []
        self.fields: list[PickField] = []
        self.message = ""
        self.text: str | None = None
        self.list = AssistList(self)
        self.where = Static("", classes="sa-line", markup=False)
        self.trail = Static("", classes="sa-line", markup=False)
        self.details = Static("", classes="sa-details", markup=False)

    def compose_content(self) -> ComposeResult:
        yield self.where
        yield Label(_("~M~odels and fields"), link=self.list)
        yield self.trail
        with Vertical(classes="sa-list"):
            yield Filtered(self.list)
        yield self.details
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~P~ath"), CM_WRITE_PATH, is_default=True, id="path")
            yield Button(_("~N~ame"), CM_WRITE_NAME, id="name")
            yield Button(_("~E~nv model"), CM_WRITE_MODEL, id="model")
            yield Button(_("Model n~a~me"), CM_WRITE_MODEL_NAME, id="model_name")
            yield Button(_("~V~alue"), CM_WRITE_VALUE, id="value")
            if len(self.sources) > 1:
                yield Button(_("~S~ource"), CM_SOURCE, id="source")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.load_models()
        self.call_after_refresh(self.list.focus)

    # ------------------------------------------------------------ the steps
    @property
    def current_model(self) -> str | None:
        """The model whose fields are listed: the last relation's comodel, or the first model."""
        if self.model is None:
            return None
        return self.steps[-1][1] if self.steps else self.model

    def load_models(self) -> None:
        self.model, self.steps, self.values_of, self.fields = None, [], None, []
        self._show_rows([], _("(reading...)"))
        self.run_worker(self._models(), group="assist", exclusive=True)

    async def _models(self) -> None:
        found = await self.catalog.models(self.source)
        if isinstance(found, str):
            self.models = []
            self._show_rows([], found)
        else:
            self.models = found
            self._show_rows([m.row() for m in found])

    def open_model(self, model: str) -> None:
        self.values_of = None
        self._show_rows([], _("(reading the fields of {model}...)").format(model=model))
        self.run_worker(self._fields(model), group="assist", exclusive=True)

    async def _fields(self, model: str) -> None:
        found = await self.catalog.fields(self.source, model)
        if isinstance(found, str):
            self.fields = []
            self._show_rows([], found)
        else:
            self.fields = found
            self._show_rows([f.row() for f in found])

    def _show_rows(self, rows: list[str], message: str = "") -> None:
        self.message = message
        self.list.filter_text = ""
        self.list.set_list(rows)
        if rows:
            self.list.focus_item(0)
        self.show_trail()
        self.show_details()

    def back(self) -> None:
        """One step back: from a selection's values to the fields, from a relation to the model before it, from
        the first model's fields to the models."""
        if self.values_of is not None:
            self.values_of = None
            self.open_model(self.current_model or "")
        elif self.steps:
            self.steps.pop()
            self.open_model(self.current_model or "")
        elif self.model is not None:
            self.model = None
            self.fields = []
            self._show_rows([m.row() for m in self.models], "" if self.models else self.message)

    def on_list_viewer_item_selected(self, message) -> None:
        """Enter: a model opens its fields, a relation its comodel's, a selection its values; on any other field,
        or on a value, the default button writes."""
        message.stop()
        index = self.list.current
        if self.model is None:
            if 0 <= index < len(self.models):
                self.model = self.models[index].name
                self.open_model(self.model)
            return
        if self.values_of is not None:
            self.end_modal(CM_WRITE_VALUE)
            return
        chosen = self.fields[index] if 0 <= index < len(self.fields) else None
        if chosen is None:
            return
        if chosen.relational:
            self.steps.append((chosen.name, chosen.relation or ""))
            self.open_model(chosen.relation or "")
        elif chosen.selection:
            self.values_of = chosen
            self._show_rows([f"{value!r:<24} {label}" for value, label in chosen.selection])
        else:
            self.end_modal(CM_WRITE_PATH)

    # ------------------------------------------------------------ what is shown
    def show_trail(self) -> None:
        if self.model is None:
            self.trail.update(_("Models: Enter opens one's fields"))
            return
        bits = [self.model] + [f"{name} → {comodel}" for name, comodel in self.steps]
        if self.values_of is not None:
            bits.append(_("{field}: its values").format(field=self.values_of.name))
        self.trail.update(" > ".join(bits) + _("   (Backspace: back)"))

    def show_details(self) -> None:
        if not self.is_mounted:
            return
        shown, total = self.list.filter_counts() if getattr(self.list, "_shown", None) is not None else (0, 0)
        where = _("Source: {source}").format(source=self.catalog.label(self.source))
        if len(self.sources) > 1:
            where += _("   (Source: the other one)")
        self.where.update(where)
        if self.message:
            self.details.update(self.message)
            return
        index = self.list.current
        if self.model is None:
            model = self.models[index] if 0 <= index < len(self.models) else None
            self.details.update(" · ".join(x for x in (model.name, model.description or "", model.kind,
                                                        model.module) if x) if model else "")
        elif self.values_of is not None:
            values = self.values_of.selection or ()
            self.details.update(_("Enter or Value writes {value}").format(value=repr(values[index][0]))
                                if 0 <= index < len(values) else "")
        else:
            field = self.fields[index] if 0 <= index < len(self.fields) else None
            self.details.update(field.details() if field else "")
        if total and not shown:
            self.details.update(_("Nothing matches the filter."))

    # ------------------------------------------------------------ the buttons
    def chosen_path(self) -> tuple[str, list[str]] | None:
        """The first model and the fields walked, with the field under the bar (on the fields' list)."""
        if self.model is None:
            index = self.list.current
            return (self.models[index].name, []) if 0 <= index < len(self.models) else None
        path = [name for name, _comodel in self.steps]
        if self.values_of is not None:
            path.append(self.values_of.name)
        else:
            index = self.list.current
            if 0 <= index < len(self.fields):
                path.append(self.fields[index].name)
        return self.model, path

    def chosen_value(self):
        if self.values_of is None:
            return None
        index = self.list.current
        values = self.values_of.selection or ()
        return values[index][0] if 0 <= index < len(values) else None

    def on_command_message(self, message) -> None:
        if message.command in self.OWN:
            message.stop()
            message.prevent_default()
            if message.command == CM_SOURCE:
                self.source = self.sources[(self.sources.index(self.source) + 1) % len(self.sources)]
                self.load_models()
                self.list.focus()
            else:
                self.end_modal(message.command)

    def valid(self, command) -> bool:
        what = WRITES.get(command)
        if what is None:
            return True
        chosen = self.chosen_path()
        if chosen is None:
            self.app.bell()
            return False
        model, path = chosen
        try:
            self.text = insertion(what, model, path, self.chosen_value())
        except NotWritable as exc:
            self.details.update(str(exc))
            self.app.bell()
            return False
        return True


class ShellAssistMixin:
    """Edit > Insert model or field... on the active Odoo shell window, mixed into the app."""

    async def insert_in_shell(self, window) -> bool:
        """The picker on ``window`` (an Odoo shell), then its text at the prompt. True when something was
        written."""
        view = window.view
        if view.session is None or view.ended:
            await self.run_dialog(information(_("Insert model or field"), _(  # type: ignore[attr-defined]
                "This Odoo shell has ended: there is no prompt to write at.")))
            return False
        catalog = getattr(window, "catalog", None)
        if catalog is None:
            catalog = window.catalog = ShellCatalog(self, self.folder, window.instance)  # type: ignore[attr-defined]
        sources = catalog.sources()
        if not sources:
            await self.run_dialog(information(_("Insert model or field"), _(  # type: ignore[attr-defined]
                "Nothing to pick from: open the folder of the addons, or give the instance a JSON-2 route.")))
            return False
        dialog = AssistDialog(catalog, sources)
        result = await self.run_dialog(dialog)  # type: ignore[attr-defined]
        written = False
        if result in WRITES and dialog.text and view.session is not None and not view.ended:
            if view.session.send_paste(dialog.text):
                written = True
            else:
                self.notify(_("The console would not take the text: nothing was written."),  # type: ignore[attr-defined]
                            severity="warning")
        self.call_after_refresh(self._back_to_shell, view)  # type: ignore[attr-defined]
        return written

    def _back_to_shell(self, view) -> None:
        """The keyboard goes back to the shell, as if its console had been clicked (the view may still have the
        focus, which then does not change: ``released`` is set here)."""
        view.focus()
        view.released = False
        view.refresh()
