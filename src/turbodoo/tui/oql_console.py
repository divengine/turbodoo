# SPDX-License-Identifier: GPL-3.0-or-later
"""The OQL console (docs/architecture/oql.md, sections 6.3, 6.4 and 8; step 4).

- **Instances > OQL console**: a window on one instance. At the top an OQL editor (the colours, problems and
  completion of ``.oql`` files, and a history: Up and Down on an empty editor); under it a line naming the target,
  the records and the time; at the bottom the results in TurboFrame's ``RecordTable``, a page at a time, sorted
  by a click on a column's title and filtered by typing over the table.
- **Run > Run** (Ctrl+F9) in the console, or in a ``.oql`` window, runs the statement at the cursor (or the
  selection, statement after statement). A ``.oql`` window shows its results in the console of its instance.
- A change (``UPDATE``, ``INSERT``, ``DELETE``) is previewed and confirmed on its own in ``ChangeDialog``, whose
  default button is Cancel; a ``DELETE`` asks for the number of records. Cancel stops the statements after it.
- The table's actions (Alt+F10): a query on the record a many2one names, Copy as Python, Send to Odoo shell,
  Copy as CSV, Save as .oql, and the calls sent. Its cell editing is off: a change is always a statement.
- **Instances > OQL journal**: the changes made (newest first); Undo writes the statements that put a change back
  into a new window, never runs them.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from dataclasses import dataclass, replace

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from turboframe.ui.data import Column as TableColumn
from turboframe.ui.data import Query, RecordTable
from turboframe.ui.filter import Filtered, _Filter
from turboframe.ui.windows import _TVWindow

from turbodoo.core.oql import X2MANY, Column, OqlError, Plan, cell, parse, statement_at
from turbodoo.core.problems import Problem
from turbodoo.i18n import _, ngettext
from turbodoo.services.oql import Applied, Journal, Preview, Rows, undo_text, utcnow
from turbodoo.tui.connections import PickList
from turbodoo.tui.dialogs import Dialog, FileDialog, MessageBox, information
from turbodoo.tui.editor import CodeEditor
from turbodoo.tui.oql import directive_instance

CM_OQL_CONSOLE = Command.USER + 470   # Instances > OQL console
CM_OQL_JOURNAL = Command.USER + 471   # Instances > OQL journal
OQL_COMMANDS = {CM_OQL_CONSOLE, CM_OQL_JOURNAL}
CM_COPY_PYTHON = Command.USER + 472   # the table's actions
CM_SEND_SHELL = Command.USER + 473
CM_COPY_CSV = Command.USER + 474
CM_SAVE_OQL = Command.USER + 475
CM_CALLS = Command.USER + 476
CM_RELATED = Command.USER + 480       # + the column: a query on the record that many2one names
SHOWN = 50                            # records a confirmation lists (section 6.3)
FILTER_AFTER = 0.4                    # seconds without a key before the table is filtered again
FILTERED_TYPES = frozenset({"char", "text", "html", "selection", "many2one"})
VERBS = {"update": _("Update"), "insert": _("Create"), "delete": _("Delete")}


# ------------------------------------------------------------------ the results

def shown(value: object) -> str:
    """A cell as text: empty for nothing (Odoo's False of an empty field), names joined for an x2many."""
    if value is None or value is False:
        return ""
    if isinstance(value, list):
        return ", ".join(shown(v) for v in value)
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def raw(row: dict, path: str) -> object:
    """A records row's value along ``path``, as the server sent it (a many2one: ``{"id": .., "display_name": ..}``)."""
    value: object = row
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


class OqlSource:
    """The pages of one SELECT for ``RecordTable`` (TurboFrame's ``DataSource``). The first page also gives the
    count: ``count`` reads it, ``fetch`` hands it over. What was sent, the target and the time are kept for the
    status line and Details; a refusal in ``problem``."""

    def __init__(self, session, plan: Plan, page: int = 200) -> None:
        self.session = session
        self.plan = plan
        self.page = page
        self.total = 0
        self.calls: list = []
        self.elapsed = 0.0
        self.where = None
        self.problem: Problem | None = None
        self._first: tuple[Query, list] | None = None

    def columns(self) -> tuple[Column, ...]:
        return self.plan.columns or (Column("count", "__count"),)

    def sortable(self, column: Column) -> bool:
        field = column.field
        return (self.plan.kind == "records" and field is not None and column.path is not None
                and "." not in column.path and field.store and field.type not in X2MANY | {"binary"})

    @property
    def filterable(self) -> bool:
        return self.plan.kind == "records" and any(self._filtered())

    def _filtered(self) -> list[str]:
        return [c.path for c in self.columns() if c.field is not None and c.path and c.field.type in FILTERED_TYPES]

    def plan_for(self, query: Query) -> Plan:
        """The statement's plan with the table's sort and filter: a sort replaces its ORDER BY, a filter is one
        more condition (any text column holds the text)."""
        plan = self.plan
        if query.sort is not None:
            column = next((c for c in self.columns() if c.key == query.sort), None)
            if column is not None and self.sortable(column):
                plan = replace(plan, order=f"{column.path} {'desc' if query.descending else 'asc'}")
        if query.filter and self.filterable:
            paths = self._filtered()
            plan = replace(plan, domain=[*plan.domain, *(["|"] * (len(paths) - 1)),
                                         *([path, "ilike", query.filter] for path in paths)])
        return plan

    async def _page(self, query: Query, offset: int, limit: int) -> list[dict]:
        started = time.monotonic()
        answer = await self.session.rows(self.plan_for(query), offset, limit)
        self.elapsed += time.monotonic() - started
        if not answer.ok:
            self.problem = answer.problems[0]
            self.total = offset
            return []
        page: Rows = answer.value
        self.problem = None
        self.where = page.where
        self.calls.extend(page.calls)
        rows = [{**row, "__n": offset + n} for n, row in enumerate(page.rows)]
        self.total = page.total if page.total is not None else offset + len(rows) + (1 if page.more else 0)
        return rows

    async def count(self, query: Query) -> int:
        self.calls, self.elapsed = [], 0.0
        self._first = (query, await self._page(query, 0, self.page))
        return self.total

    async def fetch(self, query: Query, offset: int, limit: int) -> list[dict]:
        if offset == 0 and self._first is not None and self._first[0] == query:
            rows, self._first = self._first[1], None
            return rows
        return await self._page(query, offset, limit)

    def key(self, record: dict) -> object:
        identity = record.get("id")
        return identity if self.plan.kind == "records" and isinstance(identity, int) else ("row", record["__n"])

    async def update(self, record, column, value):  # cell editing is off in 0.4.0 (section 8)
        raise ValueError(_("A change is a statement: UPDATE ... SET ... WHERE id = ..."))


class ResultTable(_Filter, RecordTable):
    """The results: typing over the table filters them on the server (a records SELECT whose columns hold text);
    the count of a group's result grows as its pages come."""

    def __init__(self, source: OqlSource, actions) -> None:
        columns = [TableColumn(c.key, c.name, (lambda row, c=c: cell(source.plan, row, c)), shown,
                               sortable=source.sortable(c)) for c in source.columns()]
        # RecordTable.loading reads _loading, which DataTable's own start-up asks for before RecordTable sets it
        # (built inside a running app: the cursor is scrolled into view): TurboFrame v0.7.0
        self._loading = False
        super().__init__(source, columns, page_size=source.page, actions=actions, classes="oql-table")
        self._filter_timer = None

    @property
    def filter_text(self) -> str:  # the filter in force, or the one being typed
        return getattr(self, "_typing", self.query_now.filter)

    @filter_text.setter
    def filter_text(self, text: str) -> None:
        self._typing = text

    def reload(self, query: Query | None = None) -> None:
        window = next((a for a in self.ancestors if isinstance(a, OqlConsoleWindow)), None)
        if window is not None:
            window.table_says = True  # a sort or a filter asked for: the status line is the table's again
        super().reload(query)

    def apply_filter(self) -> None:
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(FILTER_AFTER, lambda: RecordTable.set_filter(self, self._typing))

    def set_filter(self, text: str) -> None:
        _Filter.set_filter(self, text)

    def filter_counts(self) -> tuple[int, int]:
        return len(self.records), self.total

    def on_key(self, event: events.Key) -> None:
        if event.key == "shift+tab":
            window = next((a for a in self.ancestors if isinstance(a, OqlConsoleWindow)), None)
            if window is not None:
                event.stop()
                event.prevent_default()
                window.editor.focus()
                return
        if self.source.filterable:
            self.filter_key(event)

    def on_record_table_loaded(self, message: RecordTable.Loaded) -> None:
        self.total = self.source.total  # a group's result: one more row while another page may follow
        self.filter_changed()


# ------------------------------------------------------------------ the console

class ConsoleEditor(CodeEditor):
    """The console's editor: OQL, and Up and Down through the statements run while it is empty (or shows one)."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text, show_line_numbers=False, classes="oql-editor")
        self.statements_run: list[str] = []
        self._at: int | None = None

    def remember(self, text: str) -> None:
        text = text.strip()
        if text and (not self.statements_run or self.statements_run[-1] != text):
            self.statements_run.append(text)
        self._at = None

    async def _on_key(self, event: events.Key) -> None:
        window = next((a for a in self.ancestors if isinstance(a, OqlConsoleWindow)), None)
        if event.key == "tab" and window is not None and window.table is not None and not self.completing:
            event.stop()
            event.prevent_default()
            window.table.focus()  # to the results (Shift+Tab there comes back)
            return
        if event.key in ("up", "down") and self.statements_run and not self.completing:
            browsing = self._at is not None and self.text == self.statements_run[self._at]
            if not self.text.strip() or browsing:
                event.stop()
                event.prevent_default()
                at = len(self.statements_run) if self._at is None else self._at
                at += -1 if event.key == "up" else 1
                if at >= len(self.statements_run):
                    self._at = None
                    self.load_text("")
                    return
                self._at = max(0, at)
                self.load_text(self.statements_run[self._at])
                self.move_cursor(self.document.end)
                return
        await super()._on_key(event)


class OqlConsoleWindow(_TVWindow):
    """Statements and their results on one instance (``oql_fixed_instance``)."""

    HINT = _("Ctrl+F9 run · Ctrl+Space complete · Up/Down history · Tab to the table · Alt+F10 actions · type over "
             "the table to filter")

    DEFAULT_CSS = """
    OqlConsoleWindow .oql-editor { height: 7; }
    OqlConsoleWindow .oql-status { height: 2; padding: 0 1; }
    OqlConsoleWindow .oql-results { height: 1fr; }
    OqlConsoleWindow .oql-table { height: 1fr; }
    """

    def __init__(self, instance: str, number: int = 0, text: str = "", *, focus: bool = True) -> None:
        self.oql_fixed_instance = instance
        self.focus_on_mount = focus
        self.editor = ConsoleEditor(text)
        self.status = Static(_("Write a statement and press Ctrl+F9: SELECT name FROM res.partner LIMIT 20"),
                             classes="oql-status", markup=False)
        self.results = Vertical(classes="oql-results")
        self.table: ResultTable | None = None
        self.source: OqlSource | None = None
        self.plan: Plan | None = None          # the last statement run (Copy as Python)
        self.table_says = False                # the status line is the table's (not a message's)
        super().__init__(_("OQL console: {name}").format(name=instance), number=number)

    @property
    def instance(self) -> str:
        return self.oql_fixed_instance

    def compose_content(self) -> ComposeResult:
        yield self.editor
        yield self.status
        yield self.results

    def on_mount(self) -> None:
        super().on_mount()
        self.editor.language = "oql"
        if self.focus_on_mount:
            self.call_after_refresh(self.editor.focus)

    # -- the editor's problems, as in a .oql window (turbodoo.tui.oql)
    def on_text_area_changed(self, event) -> None:
        event.stop()
        self.app._oql_forget_stale(self)
        self.app._oql_schedule(self)

    def on_text_area_selection_changed(self, event) -> None:
        event.stop()
        self.app._oql_forget_stale(self)

    # -- results
    def say(self, text: str, *, table: bool = False) -> None:
        """The status line. A message (a refusal, a change made) stays until the next statement: pages the table
        loads later do not write over it."""
        self.table_says = table
        self.status.update(Text(text))

    def target(self, where) -> str:
        if where is None:
            return self.instance
        user = f"{where.login} ({where.user_id})" if where.login else str(where.user_id or "?")
        return _("{instance} · {route} · database {database} · user {user}").format(
            instance=where.instance, route=where.route, database=where.database or "?", user=user)

    def show(self, source: OqlSource) -> None:
        """A SELECT's results in a new table (its columns are the statement's)."""
        self.source, self.plan = source, source.plan
        self.results.remove_children()
        actions = [(_("Query {column}").format(column=c.name), CM_RELATED + n)
                   for n, c in enumerate(source.columns())
                   if source.plan.kind == "records" and c.field is not None and c.field.type == "many2one"]
        actions += [(_("Copy as ~P~ython"), CM_COPY_PYTHON), (_("~S~end to Odoo shell"), CM_SEND_SHELL),
                    (_("Copy as ~C~SV"), CM_COPY_CSV), (_("Save as .~o~ql..."), CM_SAVE_OQL),
                    (_("Calls ~d~etails"), CM_CALLS)]
        self.table = ResultTable(source, actions)
        self.results.mount(Filtered(self.table) if source.filterable else self.table)
        self.say(_("{target} · reading...").format(target=self.target(source.session.where())), table=True)

    def on_record_table_loaded(self, message: RecordTable.Loaded) -> None:
        source = self.source
        if source is None or message.table is not self.table or not self.table_says:
            return
        if source.problem is not None:
            self.say(f"{source.problem.code.value}: {source.problem.message}", table=True)
            return
        what = ngettext("{loaded} of {total} row", "{loaded} of {total} rows", source.total).format(
            loaded=message.loaded, total=source.total) if source.plan.kind == "records" else \
            ngettext("{loaded} row", "{loaded} rows", message.loaded).format(loaded=message.loaded)
        calls = ngettext("{calls} call", "{calls} calls", len(source.calls)).format(calls=len(source.calls))
        self.say(_("{what} · {seconds:.2f} s · {calls} (Alt+F10: details)\n{target}").format(
            target=self.target(source.where), what=what, seconds=source.elapsed, calls=calls), table=True)

    def on_record_table_action(self, message: RecordTable.Action) -> None:
        message.stop()
        self.app.oql_action(self, message.command, message.records)


# ------------------------------------------------------------------ the confirmation

def preview_text(preview: Preview) -> str:
    """What a change will do, as the confirmation shows it (section 6.3)."""
    plan, where = preview.plan, preview.where
    user = f"{where.login} ({where.user_id})" if where.login else str(where.user_id)
    lines = [_("Instance {instance}, route {route}, database {database}, Odoo {version}, user {user}").format(
        instance=where.instance, route=where.route, database=where.database or "?", version=where.version or "?",
        user=user), "", plan.statement.text.strip()]
    if plan.functions:
        lines.append(_("Functions: {values}").format(values=", ".join(f"{name} = {value}" for name, value in
                                                                     plan.functions)))
    if plan.kind != "insert":
        lines.append(_("Domain: {domain}").format(domain=json.dumps(plan.domain, default=str)))
    lines.append("")
    if plan.kind == "insert":
        lines.append(ngettext("{count} record to create in {model}:", "{count} records to create in {model}:",
                              preview.count).format(count=preview.count, model=plan.model))
        for row in plan.rows[:SHOWN]:
            lines.append("  " + ", ".join(f"{k} = {json.dumps(v, default=str)}" for k, v in row.items()))
    else:
        text = ngettext("{count} record of {model} will change:", "{count} records of {model} will change:",
                        preview.count) if plan.kind == "update" else \
            ngettext("{count} record of {model} will be deleted:", "{count} records of {model} will be deleted:",
                     preview.count)
        lines.append(text.format(count=preview.count, model=plan.model))
        for record in preview.records[:SHOWN]:
            line = f"  {record.get('id')}  {record.get('display_name') or ''}"
            if plan.kind == "update":
                changes = []
                for name, value in (plan.values or {}).items():
                    old = record.get(name)
                    old = old[1] if isinstance(old, list) and len(old) == 2 else old
                    changes.append(f"{name}: {shown(old) or '(empty)'} -> {shown(value) or '(empty)'}")
                line += "   " + "; ".join(changes)
            lines.append(line)
    shown_count = len(plan.rows) if plan.kind == "insert" else len(preview.records)
    if shown_count > SHOWN:
        lines.append(_("  ... the first {shown} of {total}").format(shown=SHOWN, total=shown_count))
    if plan.kind == "delete":
        lines += ["", _("A DELETE cannot be undone: ids, attachments, chatter and related records are gone. To keep "
                        "the records, archive them instead: UPDATE {model} SET active = FALSE WHERE ...").format(
                            model=plan.model)]
    return "\n".join(lines)


class ChangeDialog(Dialog):
    """The preview of one change. Cancel is the default button; a DELETE asks for its number of records."""

    DEFAULT_CSS = """
    ChangeDialog { width: 96; height: 30; }
    ChangeDialog .oql-preview { height: 1fr; }
    ChangeDialog .dlg-row { height: 1; margin-top: 1; }
    ChangeDialog InputLine { width: 12; }
    """

    def __init__(self, preview: Preview) -> None:
        kind = preview.plan.kind
        super().__init__(title=_("Confirm the {verb}").format(verb=kind.upper()))
        self.preview = preview
        self.typed = InputLine(max_len=8) if kind == "delete" else None
        self.typed_count: int | None = None
        self.cancel_selected = False
        self.text = preview_text(preview)
        self.styles.height = min(30, self.text.count("\n") + (12 if kind == "delete" else 10))

    def compose_content(self) -> ComposeResult:
        with VerticalScroll(classes="oql-preview"):
            yield Static(Text(self.text), classes="dlg-text")
        if self.typed is not None:
            with Horizontal(classes="dlg-row"):
                yield Label(_("~T~ype {count} to delete:").format(count=self.preview.count), link=self.typed)
                yield self.typed
        with Horizontal(classes="dlg-buttons"):
            yield Button("~" + VERBS[self.preview.plan.kind] + "~", Command.YES, id="apply")
            yield Button(_("Cancel"), Command.CANCEL, is_default=True, id="cancel")

    def on_mount(self) -> None:
        super().on_mount()
        self.call_after_refresh(self._select_cancel)

    def _select_cancel(self) -> None:
        """Enter presses Cancel (Turbo Vision's current view, not only Textual's focus)."""
        for button in self.query("#cancel").results(Button):
            button.tv_select_self()
        self.cancel_selected = True

    def valid(self, command: Command) -> bool:
        if command != Command.YES:
            return True
        if self.typed is None:
            return True
        text = (self.typed.data or "").strip()
        if text != str(self.preview.count):
            self.app.bell()
            self.typed.focus()
            return False
        self.typed_count = int(text)
        return True


# ------------------------------------------------------------------ the journal

def journal_row(entry: dict) -> str:
    count = len(entry.get("created") or entry.get("ids") or entry.get("rows") or [])
    return (f"{entry.get('time', '?')}  {str(entry.get('kind', '?')).upper():6}  {entry.get('model', '?')}  "
            f"{count}  {entry.get('instance', '?')}  {entry.get('status', '?')}")


class JournalList(PickList):
    def select_item(self, item: int) -> None:
        super().select_item(item)
        dialog = next((a for a in self.ancestors if isinstance(a, JournalDialog)), None)
        if dialog is not None:
            dialog.end_modal(Command.OK)


class JournalDialog(Dialog):
    """The changes made (newest first, kept 30 days): Undo writes the statements that put one back."""

    DEFAULT_CSS = """
    JournalDialog { width: 96; height: 20; }
    JournalDialog .oql-list { height: 1fr; }
    """

    def __init__(self, entries: list[dict]) -> None:
        super().__init__(title=_("OQL journal"))
        self.entries = entries
        self.list = JournalList([journal_row(e) for e in entries])
        self.chosen: dict | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("~C~hanges (time UTC, kind, model, records, instance, status)"), link=self.list)
        with Vertical(classes="oql-list"):
            yield self.list
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~U~ndo..."), Command.OK, is_default=True, id="ok")
            yield Button(_("Close"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        super().on_mount()
        self.call_after_refresh(self.list.focus)

    def valid(self, command: Command) -> bool:
        if command == Command.OK:
            index = self.list.focused
            self.chosen = self.entries[index] if 0 <= index < len(self.entries) else None
            return self.chosen is not None
        return True


# ------------------------------------------------------------------ the shell's code

def _domain_code(domain: list) -> str:
    return "[" + ", ".join(repr(tuple(t)) if isinstance(t, list) else repr(t) for t in domain) + "]"


def python_code(plan: Plan) -> str:
    """The same query as code for the Odoo shell (section 8)."""
    model = f"env[{plan.model!r}]"
    domain = _domain_code(plan.domain)
    if plan.kind == "count":
        return f"{model}.search_count({domain})"
    if plan.kind == "groups":
        extra = f", order={plan.order!r}" if plan.order else ""
        return f"{model}.formatted_read_group({domain}, {list(plan.groupby)!r}, {list(plan.aggregates)!r}{extra})"
    if plan.kind == "records":
        names = list(dict.fromkeys(c.path.split(".")[0] for c in plan.columns if c.path))
        extra = "".join(f", {name}={value!r}" for name, value in
                        (("order", plan.order), ("limit", plan.limit), ("offset", plan.offset or None))
                        if value is not None)
        return f"{model}.search_read({domain}, {names!r}{extra})"
    if plan.kind == "insert":
        return f"{model}.create({[dict(r) for r in plan.rows]!r})"
    search = f"{model}.search({domain}" + (f", limit={plan.limit}" if plan.limit is not None else "") + ")"
    if plan.kind == "update":
        return f"{search}.write({dict(plan.values or {})!r})"
    return f"{search}.unlink()"


def csv_text(table: ResultTable) -> str:
    """The rows loaded so far, tab-separated, with the titles first."""
    columns = table.columns_def
    lines = ["\t".join(c.title for c in columns)]
    lines += ["\t".join(c.text(r).replace("\t", " ").replace("\n", " ") for c in columns) for r in table.records]
    return "\n".join(lines) + "\n"


@dataclass
class _Run:
    window: object
    console: OqlConsoleWindow
    text: str
    base: int


# ------------------------------------------------------------------ the app's side

class OqlConsoleMixin:
    """The console, Run > Run on OQL, the confirmation and the journal (mixed into the Turbodoo app)."""

    def _oql_console_init(self) -> None:
        try:
            Journal.default().prune(utcnow())  # entries older than 30 days (section 6.4)
        except OSError:
            pass

    def oql_consoles(self) -> list[OqlConsoleWindow]:
        return [w for w in self.windows() if isinstance(w, OqlConsoleWindow)]

    def oql_runs(self, window) -> bool:
        """Run > Run belongs to OQL in a console and in a ``.oql`` window."""
        if isinstance(window, OqlConsoleWindow):
            return True
        editor = getattr(window, "editor", None)
        return editor is not None and getattr(editor, "language", None) == "oql"

    async def oql_command(self, command: int, info: object = None) -> None:
        if command == CM_OQL_CONSOLE:
            name = await self.oql_ask_instance()
            if name is not None:
                self.oql_console(name)
        elif command == CM_OQL_JOURNAL:
            await self.oql_journal()

    def oql_console(self, name: str, *, focus: bool = True) -> OqlConsoleWindow:
        """The console of instance ``name``, opened when there is none."""
        window = next((w for w in self.oql_consoles() if w.instance == name), None)
        if window is None:
            window = OqlConsoleWindow(name, number=self.free_number(), focus=focus)
            self.insert_in_editor_area(window)
        elif focus:
            self.raise_window(window)
        if focus:
            self.call_after_refresh(window.editor.focus)
        return window

    # -- Run
    async def oql_run(self, window) -> None:
        """The statement at the cursor, or the selection's statements in order."""
        editor = window.editor
        text = editor.text
        start, end = (editor.document.get_index_from_location(p) for p in editor.selection)
        start, end = min(start, end), max(start, end)
        if start == end:
            span = statement_at(text, start)
            if span is None:
                self.notify(_("Nothing to run at the cursor: write a statement (SELECT ... FROM ...)"), timeout=3)
                return
            start, end = span
        if isinstance(window, OqlConsoleWindow):
            console = window
        else:
            name = self.oql_instance(window) or await self.oql_choose_instance(window)
            if name is None:
                return
            opened = any(w.instance == name for w in self.oql_consoles())
            console = self.oql_console(name, focus=False)
            if not opened:  # the new console came on top: the keyboard stays in the file
                self.call_after_refresh(self._oql_back_to, window)
        run = _Run(window, console, text[start:end], start)
        try:
            statements = parse(run.text)
        except OqlError as error:
            self._oql_refused(run, error)
            return
        if isinstance(window, OqlConsoleWindow):
            window.editor.remember(run.text)
        session = self.oql_session(console.instance)
        if session is None:
            return
        for statement in statements:
            try:
                with self.busy(_("OQL: checking the statement")):
                    planned = await session.plan(statement)
            except OqlError as error:
                self._oql_refused(run, error)
                return
            if not planned.ok:
                self._oql_problem(console, planned.problems[0])
                return
            plan = planned.value
            if plan.changes:
                if not await self.oql_change(console, session, plan):
                    return  # cancelled or refused: the statements after it do not run
            else:
                console.show(OqlSource(session, plan))

    def _oql_back_to(self, window) -> None:
        if window.is_mounted:
            self.raise_window(window)
            window.editor.focus()

    def _oql_refused(self, run: _Run, error: OqlError) -> None:
        """What the statement says wrong, where it says it."""
        message = str(error)
        if error.suggestions:
            message += _(" (did you mean {names}?)").format(names=", ".join(error.suggestions))
        if error.pos is not None:
            editor = run.window.editor
            at = editor.document.get_location_from_index(min(run.base + error.pos, len(editor.text)))
            editor.move_cursor(at)
        run.console.say(_("Not run: {message}").format(message=message))
        self.notify(message, severity="warning", timeout=4)

    def _oql_problem(self, console: OqlConsoleWindow, problem: Problem) -> None:
        console.say(f"{problem.code.value}: {problem.message}")
        self.notify(problem.message, severity="warning", timeout=4)

    async def oql_change(self, console: OqlConsoleWindow, session, plan: Plan) -> bool:
        """One change: its preview, its confirmation, then the change on the preview's ids. True when the
        statements after it may run."""
        with self.busy(_("OQL: reading what the change touches")):
            previewed = await session.preview(plan)
        if not previewed.ok:
            self._oql_problem(console, previewed.problems[0])
            return False
        preview = previewed.value
        if plan.kind != "insert" and not preview.ids:
            console.say(_("No record matches: nothing to change\n{target}").format(target=console.target(
                preview.where)))
            return True
        dialog = ChangeDialog(preview)
        if await self.run_dialog(dialog) != Command.YES:
            console.say(_("Cancelled: nothing was changed"))
            return False
        with self.busy(_("OQL: changing the records")):
            applied = await session.apply(preview, typed_count=dialog.typed_count)
        if not applied.ok:
            self._oql_problem(console, applied.problems[0])
            return False
        self._oql_applied(console, applied.value)
        return True

    def _oql_applied(self, console: OqlConsoleWindow, applied: Applied) -> None:
        plan = applied.preview.plan
        count = len(applied.ids)
        done = {"update": ngettext("{count} record of {model} updated", "{count} records of {model} updated", count),
                "delete": ngettext("{count} record of {model} deleted", "{count} records of {model} deleted", count),
                "insert": ngettext("{count} record of {model} created", "{count} records of {model} created",
                                   count)}[plan.kind]
        undo = _("Undo: Instances > OQL journal") if plan.kind != "delete" else _("a DELETE cannot be undone")
        console.plan = plan
        console.say(done.format(count=len(applied.ids), model=plan.model) + f" · {undo}\n"
                    + console.target(applied.preview.where))

    # -- the table's actions
    def oql_action(self, console: OqlConsoleWindow, command: int, records: list) -> None:
        self.run_worker(self._oql_action(console, command, records), group="oql-action", exclusive=True)

    async def _oql_action(self, console: OqlConsoleWindow, command: int, records: list) -> None:
        source, table = console.source, console.table
        if source is None or table is None:
            return
        if command >= CM_RELATED:
            columns = source.columns()
            column = columns[command - CM_RELATED] if command - CM_RELATED < len(columns) else None
            value = raw(records[0], column.path) if records and column is not None and column.path else None
            if not isinstance(value, dict) or not isinstance(value.get("id"), int) or column.field is None:
                self.notify(_("This record names no {column}").format(column=column.name if column else "?"),
                            timeout=3)
                return
            console.editor.load_text(f"SELECT * FROM {column.field.relation} WHERE id = {value['id']}")
            await self.oql_run(console)
        elif command == CM_COPY_PYTHON:
            self.copy_to_clipboard(python_code(console.plan or source.plan))
            self.notify(_("Copied as Python"), timeout=2)
        elif command == CM_SEND_SHELL:
            await self._oql_send_to_shell(console, python_code(console.plan or source.plan))
        elif command == CM_COPY_CSV:
            self.copy_to_clipboard(csv_text(table))
            self.notify(_("{rows} rows copied, tab-separated").format(rows=len(table.records)), timeout=2)
        elif command == CM_SAVE_OQL:
            await self._oql_save(console)
        elif command == CM_CALLS:
            calls = "\n".join(f"POST /json/2/{c.model}/{c.method} {json.dumps(dict(c.params), default=str)}"
                              for c in source.calls) or _("No call was sent.")
            await self.run_dialog(information(_("Calls sent"), calls))

    async def _oql_save(self, console: OqlConsoleWindow) -> None:
        """The console's text into a ``.oql`` file (the first line names its instance), then opened."""
        start = self.folder or Path.cwd()
        dialog = FileDialog(_("Save as .oql"), start, name="query.oql", ok_label=_("~S~ave"))
        if await self.run_dialog(dialog) != Command.OK or dialog.chosen is None:
            return
        target = dialog.chosen.resolve()
        if target.suffix != ".oql":
            target = target.with_name(target.name + ".oql")
        if target.exists():
            box = MessageBox(_("Save as .oql"), _("{name} exists. Replace it?").format(name=target.name),
                             [(_("~Y~es"), Command.YES, "yes"), (_("~N~o"), Command.NO, "no")], default=1)
            if await self.run_dialog(box) != Command.YES:
                return
        text = console.editor.text.strip()
        if directive_instance(text) is None:
            text = f"-- turbodoo: instance={console.instance}\n{text}"
        try:
            target.write_text(text + "\n", encoding="utf-8", newline="\n")
        except OSError as exc:
            await self.run_dialog(information(_("Save as .oql"), str(exc)))
            return
        await self.open_file(target)

    async def _oql_send_to_shell(self, console: OqlConsoleWindow, code: str) -> None:
        """Written at the prompt of an open Odoo shell (of the console's instance first), never run."""
        shells = [w for w in self.shell_windows() if w.view.session is not None and not w.view.ended]
        shells.sort(key=lambda w: getattr(w, "instance", None) != console.instance)
        if not shells:
            await self.run_dialog(information(_("Send to Odoo shell"), _(
                "No Odoo shell is open: Instances > Odoo shell opens one. The code is copied instead.")))
            self.copy_to_clipboard(code)
            return
        if shells[0].view.session.send_paste(code):
            self.raise_window(shells[0])
            self.call_after_refresh(self._back_to_shell, shells[0].view)
        else:
            self.notify(_("The console would not take the text: nothing was written."), severity="warning")

    # -- the journal
    async def oql_journal(self) -> None:
        journal = Journal.default()
        entries = []
        for path in journal.entries():
            try:
                entries.append(journal.read(path))
            except (OSError, ValueError):
                continue
        if not entries:
            await self.run_dialog(information(_("OQL journal"), _(
                "No change was made with OQL in the last 30 days.")))
            return
        dialog = JournalDialog(entries)
        if await self.run_dialog(dialog) != Command.OK or dialog.chosen is None:
            return
        text = undo_text(dialog.chosen)
        if text is None:
            why = _("A DELETE cannot be undone: its journal entry keeps the values read, for reference only.") \
                if dialog.chosen.get("kind") == "delete" else _("This change did not run: there is nothing to undo.")
            await self.run_dialog(information(_("Undo"), why))
            return
        try:
            path = journal.undo_file(dialog.chosen, f"-- turbodoo: instance={dialog.chosen.get('instance')}\n{text}")
        except OSError as exc:
            await self.run_dialog(information(_("Undo"), str(exc)))
            return
        await self.open_file(path)
        self.notify(_("Undo is written, not run: read it, then Ctrl+F9 on each statement"), timeout=4)
