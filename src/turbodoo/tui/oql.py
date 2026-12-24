# SPDX-License-Identifier: GPL-3.0-or-later
"""OQL in the editor (docs/architecture/oql.md, section 7, step 3): ``.oql`` files with colours, their problems
underlined once the keys stop, and completion of models, fields and paths from the window's instance.

- The instance of a ``.oql`` window: the file's first line when it names one (``-- turbodoo: instance=dev``),
  else the one chosen for that window, else the workspace's only instance with a JSON-2 route. It is asked for
  (``InstanceDialog``) only when the user completes explicitly (Ctrl+Space), never while typing.
- What is read from the instance (its models, each model's fields) goes through ``turbodoo.services.oql`` and
  so through the gate of its route: read once per run, never written.
- Problems: the syntax of every statement, and the names of those whose models' fields are read.

Running a statement (Run > Run) and its results are the OQL console's: turbodoo.tui.oql_console.
"""

from __future__ import annotations

import re

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.label import Label
from turboframe.lsp.session import ServerDiagnostic

from turbodoo.core.oql import NotLoaded, issues, suggest
from turbodoo.i18n import _
from turbodoo.services.livemodels import json2_instances, read_index
from turbodoo.services.oql import Journal, OqlSession
from turbodoo.tui.completion import Completion, CompletionResult
from turbodoo.tui.connections import PickList
from turbodoo.tui.dialogs import Dialog

LANGUAGE = "oql"
CHECK_AFTER = 0.4  # seconds without a key before the problems are drawn again
DIRECTIVE = re.compile(r"\A[ \t]*--[ \t]*turbodoo:[ \t]*instance=([A-Za-z0-9_.-]+)")
WORD = re.compile(r"[A-Za-z_][\w.]*$")


def directive_instance(text: str) -> str | None:
    """The instance the file's first line names (``-- turbodoo: instance=dev``), if any."""
    match = DIRECTIVE.match(text)
    return match.group(1) if match else None


class InstanceList(PickList):
    """Enter (or a double click) chooses the instance."""

    def select_item(self, item: int) -> None:
        super().select_item(item)
        dialog = next((a for a in self.ancestors if isinstance(a, InstanceDialog)), None)
        if dialog is not None:
            dialog.end_modal(Command.OK)


class InstanceDialog(Dialog):
    """The instance a ``.oql`` window reads its models from and runs on."""

    DEFAULT_CSS = """
    InstanceDialog { width: 70; height: 16; }
    InstanceDialog .oql-list { height: 1fr; }
    """

    def __init__(self, names: list[str], rows: list[str], selected: int = 0) -> None:
        super().__init__(title=_("OQL instance"))
        self.names = names
        self.list = InstanceList(rows)
        self.selected = selected
        self.chosen: str | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("~I~nstance of this window (a JSON-2 route)"), link=self.list)
        with Vertical(classes="oql-list"):
            yield self.list
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~O~K"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        if 0 < self.selected < len(self.names):
            self.list.focus_item(self.selected)
        self.call_after_refresh(self.list.focus)

    def valid(self, command: Command) -> bool:
        if command == Command.OK:
            index = self.list.focused
            self.chosen = self.names[index] if 0 <= index < len(self.names) else None
            return self.chosen is not None
        return True


class OqlEditorMixin:
    """``.oql`` windows: problems, completion and their instance (mixed into the Turbodoo app, before its
    LspMixin, whose completion it takes over for OQL)."""

    def _oql_init(self) -> None:
        self._oql_sessions: dict[str, OqlSession] = {}
        self._oql_models: dict[str, dict[str, str]] = {}
        self._oql_chosen: dict[int, str] = {}   # id(window) -> the instance chosen for it
        self._oql_timers: dict[int, object] = {}
        self._oql_checked: dict[int, str] = {}  # id(window) -> the text its problems were found in
        self._oql_inspector = None

    # ------------------------------------------------------------ the instance
    def _oql_json2(self) -> list[str]:
        inspector = self.inspector()
        return json2_instances(inspector) if inspector is not None else []

    def oql_instance(self, window) -> str | None:
        """The window's instance without asking: an OQL console's own, the file's first line, the one chosen for
        it, or the only one."""
        fixed = getattr(window, "oql_fixed_instance", None)
        if fixed is not None:
            return fixed
        names = self._oql_json2()
        named = directive_instance(window.editor.text)
        if named is not None:
            return named if named in names else None
        chosen = self._oql_chosen.get(id(window))
        if chosen in names:
            return chosen
        return names[0] if len(names) == 1 else None

    async def oql_choose_instance(self, window) -> str | None:
        """Ask which instance the window uses (when its first line does not say), and remember it."""
        fixed = getattr(window, "oql_fixed_instance", None)
        if fixed is not None:
            return fixed
        named = directive_instance(window.editor.text)
        names = self._oql_json2()
        if named is not None:
            if named not in names:
                self.notify(_("No instance named {name} with a JSON-2 route: Instances > Manage connections").format(
                    name=named), timeout=4)
                return None
            return named
        chosen = await self.oql_ask_instance(self._oql_chosen.get(id(window)))
        if chosen is not None:
            self._oql_chosen[id(window)] = chosen
        return chosen

    async def oql_ask_instance(self, current: str | None = None) -> str | None:
        """An instance with a JSON-2 route: the only one, or the one chosen in ``InstanceDialog``."""
        names = self._oql_json2()
        if not names:
            self.notify(_("No instance of this workspace has a JSON-2 route: Instances > Manage connections adds "
                          "one."), timeout=4)
            return None
        if len(names) == 1:
            return names[0]
        instances = self.inspector().opened.workspace.instances
        rows = [f"{n}  {instances[n].label or ''}".rstrip() for n in names]
        dialog = InstanceDialog(names, rows, names.index(current) if current in names else 0)
        if await self.run_dialog(dialog) != Command.OK or dialog.chosen is None:
            return None
        return dialog.chosen

    def oql_session(self, name: str) -> OqlSession | None:
        """One OQL session per instance, while the settings are the same."""
        inspector = self.inspector()
        if inspector is None:
            return None
        if inspector is not self._oql_inspector:
            self._oql_sessions, self._oql_models, self._oql_inspector = {}, {}, inspector
        session = self._oql_sessions.get(name)
        if session is None:
            session = self._oql_sessions[name] = OqlSession(inspector, name, journal=Journal.default())
        return session

    def _oql_fields(self, name: str | None):
        session = self._oql_sessions.get(name) if name else None

        def known(model: str):
            if session is None or not session.knows(model):
                raise NotLoaded(model)
            return session.known(model)
        return known

    async def _oql_model_names(self, name: str) -> dict[str, str]:
        if name not in self._oql_models:
            inspector = self.inspector()
            outcome = await read_index(inspector, name) if inspector is not None else None
            if outcome is None or not outcome.ok:
                return {}
            self._oql_models[name] = {m: (live.description or "") for m, live in outcome.value.models.items()}
        return self._oql_models[name]

    # ------------------------------------------------------------ problems
    def _oql_window(self, window) -> bool:
        editor = getattr(window, "editor", None)
        return editor is not None and editor.language == LANGUAGE

    def after_open(self, window) -> None:
        super().after_open(window)
        self._oql_schedule(window)

    def editor_changed(self, window) -> None:
        self._oql_forget_stale(window)
        super().editor_changed(window)
        self._oql_schedule(window)

    def cursor_moved(self, window) -> None:
        self._oql_forget_stale(window)  # an edit moves the cursor before it is reported as a change
        super().cursor_moved(window)

    def _oql_forget_stale(self, window) -> None:
        """Problems found in another text: their offsets mean nothing now (drawn again once the keys stop)."""
        editor = getattr(window, "editor", None)
        if (self._oql_window(window) and editor.diagnostics
                and self._oql_checked.get(id(window)) != editor.text):
            editor.set_diagnostics([])

    def _oql_schedule(self, window) -> None:
        """The problems again once the keys stop (and once the window is on the desktop)."""
        if not self._oql_window(window):
            return
        timer = self._oql_timers.pop(id(window), None)
        if timer is not None:
            timer.stop()
        self._oql_timers[id(window)] = self.set_timer(CHECK_AFTER, lambda: self.oql_check(window))

    def oql_check(self, window) -> None:
        """Underline the problems of the window's statements (names too, where the fields are read)."""
        self._oql_timers.pop(id(window), None)
        if not window.is_mounted or not self._oql_window(window):
            return
        editor = window.editor
        text = editor.text
        found = issues(text, self._oql_fields(self.oql_instance(window)))
        diagnostics = []
        for issue in found:
            row, column = editor.document.get_location_from_index(issue.start)
            diagnostics.append(ServerDiagnostic(issue.start, issue.end, issue.severity, issue.message, row, column))
        self._oql_checked[id(window)] = text
        editor.set_diagnostics(diagnostics)

    # ------------------------------------------------------------ completion
    def lsp_complete(self, view, explicit: bool) -> None:
        if view.language != LANGUAGE:
            super().lsp_complete(view, explicit)
            return
        offset = view._caret_index()
        if offset is None:
            view.hide_completion()
            return
        text = view.text
        before = text[:offset]
        if not explicit and not (WORD.search(before) or before.endswith(".")):
            view.hide_completion()
            return
        self._oql_complete(view, text, offset, explicit)

    @work(group="oql-completion", exclusive=True)
    async def _oql_complete(self, view, text: str, offset: int, explicit: bool) -> None:
        window = next((a for a in view.ancestors if hasattr(a, "editor")), None)
        name = self.oql_instance(window) if window is not None else None
        if name is None and explicit and window is not None:
            name = await self.oql_choose_instance(window)
        models: dict[str, str] = {}
        session = self.oql_session(name) if name else None
        if session is not None:
            models = await self._oql_model_names(name)
        found = suggest(text, offset, models, self._oql_fields(name))
        for _round in range(8):  # each round reads the fields of one more model along the path
            if found.need is None or session is None:
                break
            read = await session.fields(found.need)
            if not read.ok:
                if explicit:
                    problem = read.problems[0]
                    self.notify(f"{problem.code.value}: {problem.message}", timeout=4)
                break
            found = suggest(text, offset, models, self._oql_fields(name))
        if view.text != text or view._caret_index() != offset:
            return  # typed meanwhile: a newer question is on its way
        if window is not None and found.need is None:
            self.oql_check(window)  # the fields read may show more problems
        items = [Completion(label, label, detail) for label, detail in found.items]
        if not items and explicit and found.need is not None:
            self.notify(_("Choose the instance of this window to complete its names (Ctrl+Space)"), timeout=3)
        view.show_completion(CompletionResult(found.start, found.prefix, items), explicit)
