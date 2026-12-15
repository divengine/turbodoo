# SPDX-License-Identifier: GPL-3.0-or-later
"""Window > Models: the Odoo models of the open folder, by module, read from the source (nothing is run).

The models come from ``turbodoo.services.models`` (the addons' Python, parsed with ``ast``), read in the
background when the window opens and again on Ctrl+R. One tree, three views of it:

- **modules**: each addon, with the models it defines (``M``) and those it extends (``E``); typing filters
  by module or model name (the technical name or the description);
- **a model** (Right or Space unfolds it): its fields (type, comodel, related, compute, the module that
  declares it), the fields it copies from its parents, the addons that extend it, and what stays unresolved;
- **its relations**: each relational field, ``_inherits`` and parent, unfolding into the target's own
  relations one more step (depth 2 at most: the neighbourhood, never the whole graph), and the fields of
  other models that point to it.

Enter on a model, a field, an extension or a relation opens its source at that line in the editor.

Ctrl+E (or Window > Odoo models source) chooses where the models come from (#36): the folder (the
default, as above), an instance of the workspace with a JSON-2 route (its ``ir.model``, live and
read-only: ``turbodoo.services.livemodels``), or both, compared. Unfolding a live model reads its fields
then (``fields_get``), one model at a time. Compared, each model and field present only in the source
(its module is not installed, or not upgraded) or only in the instance (an addon outside the folder) is
marked, and what the instance refused to say is marked denied, never missing. The secret comes from the
route's credential provider; the ``session`` provider asks once per run.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Tree
from textual_vision.button import Button
from textual_vision.constants import Command, OptionFlag
from textual_vision.group import TVViewMixin
from textual_vision.label import Label
from turboframe.ui.filter import Filtered, FilteredTree
from turboframe.ui.windows import _TVWindow

from turbodoo.core.livemodels import (
    MARKS,
    NO_MODULE,
    Comparison,
    FieldDiff,
    LiveFields,
    LiveIndex,
    Presence,
    Status,
    compare_fields,
    compare_models,
)
from turbodoo.core.models import MAX_DEPTH, Edge, ModelIndex, Why
from turbodoo.core.problems import ErrorCode, Problem
from turbodoo.core.pysymbols import Symbol
from turbodoo.i18n import _
from turbodoo.services.livemodels import json2_instances, read_fields, read_index
from turbodoo.services.models import ModelScan, scan_models
from turbodoo.tui import themes
from turbodoo.tui.connections import PickList
from turbodoo.tui.dialogs import Dialog, information

CM_MODELS = Command.USER + 440
CM_MODELS_SOURCE = Command.USER + 441  # Ctrl+E in the window, Window > Odoo models source
FOLDER, BOTH, INSTANCE = "folder", "both", "instance"
MAX_ROWS = 400  # rows under one node (a model's fields, a module's models): the rest is summed up


@dataclass
class Row:
    """What a row of the tree is. ``path`` and ``line`` (1-based) say where Enter goes, if anywhere."""

    kind: str            # module, model, extended, group, field, extension, relation, note
    text: str            # what is matched by the filter
    model: str | None = None
    path: Path | None = None
    line: int = 0
    column: int = 0
    name: str = ""       # what is selected at the line
    depth: int = 0       # a relation's step from the model (1, 2)
    loaded: bool = False
    live: bool = False   # a model read from the instance (not from the folder)
    mark: str = ""       # the comparison's mark, at the end of the label
    presence: Presence | None = None


LETTERS = {"module": ("#", "yellow"), "model": ("M", "lightcyan"), "extended": ("E", "lightcyan"),
           "field": ("F", "lightgreen"), "extension": ("E", "lightmagenta"), "relation": ("R", "lightgreen"),
           "incoming": ("←", "lightgreen"), "parent": ("P", "lightmagenta"), "unresolved": ("?", "lightred"),
           "group": (" ", "lightgray"), "note": (" ", "lightgray")}
MARK_COLOURS = {Presence.SOURCE_ONLY: "lightred", Presence.INSTANCE_ONLY: "yellow", Presence.DENIED: "lightmagenta",
                Presence.UNKNOWN: "lightgray", Presence.BOTH: "lightcyan"}


def mark(presence: Presence | None, reason: str = "", differs: str = "") -> str:
    """``  [only in the source: module x is not installed]``; nothing for a model or field in both."""
    if differs:
        return f"  [{_('differs')}: {differs}]"
    if presence is None or presence is Presence.BOTH:
        return ""
    return f"  [{_(MARKS[presence])}{': ' + reason if reason else ''}]"


class ModelsTree(FilteredTree, Tree[Row], TVViewMixin):
    ICON_NODE = "► "
    ICON_NODE_EXPANDED = "▼ "
    BINDINGS = [
        Binding("right", "unfold", "Unfold", show=False),
        Binding("left", "fold", "Fold", show=False),
        Binding("space", "toggle_node", "Fold or unfold", show=False),
        Binding("ctrl+r", "reload", "Read again", show=False),
        # Ctrl+I is Tab in a terminal: Ctrl+E chooses where the models come from
        Binding("ctrl+e", "source", "Source: folder or instance", show=False),
    ]
    DEFAULT_CSS = """
    ModelsTree { background: $turbodoo-editor-bg; color: $turbodoo-editor-text; padding: 0; scrollbar-size: 1 1; }
    ModelsTree > .tree--guides, ModelsTree > .tree--guides-hover, ModelsTree > .tree--guides-selected {
        color: $turbodoo-editor-gutter;
    }
    ModelsTree > .tree--cursor, ModelsTree:focus > .tree--cursor {
        color: $turbodoo-editor-selection; background: $turbodoo-editor-selection-bg; text-style: none;
    }
    ModelsTree > .tree--highlight, ModelsTree > .tree--highlight-line { background: $turbodoo-editor-bg; }
    """

    def __init__(self, window: ModelsWindow) -> None:
        super().__init__("models")
        self.owner = window
        self.show_root = False
        self.auto_expand = False  # Enter opens the source; Space and the arrows fold
        self.guide_depth = 2
        self.tv_options = OptionFlag.SELECTABLE

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.repaint())

    def repaint(self) -> None:
        self._invalidate()
        self.refresh()

    def filter_text_of(self, node) -> str:
        return node.data.text if node.data is not None else str(node.label)

    def render_label(self, node, base_style, style):
        row: Row | None = node.data
        prefix = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE) if node.allow_expand else "  "
        if row is None:
            return Text.assemble((prefix, base_style), (str(node.label), base_style + style))
        letter, slot = LETTERS.get(row.kind, (" ", "lightgray"))
        label = Text.assemble((letter, Style(color=themes.current().hex(slot), bold=True)), " ", str(node.label))
        if row.kind in ("group", "note"):
            label = Text(str(node.label), Style(dim=row.kind == "note"))
        if row.mark and label.plain.endswith(row.mark):
            colour = themes.current().hex(MARK_COLOURS.get(row.presence, "lightgray"))
            label.stylize(Style(color=colour), len(label) - len(row.mark), len(label))
        if self.cursor_node is node:
            label.stylize(style)
        return Text.assemble((prefix, base_style), label)

    def action_unfold(self) -> None:
        node = self.cursor_node
        if node is not None and node.allow_expand:
            if node.is_expanded and node.children:
                self.move_cursor(node.children[0])
            else:
                node.expand()

    def action_fold(self) -> None:
        node = self.cursor_node
        if node is None:
            return
        if node.allow_expand and node.is_expanded:
            node.collapse()
        elif node.parent is not None and node.parent is not self.root:
            self.move_cursor(node.parent)

    def action_toggle_node(self) -> None:
        node = self.cursor_node
        if node is not None and node.allow_expand:
            node.toggle()

    def action_reload(self) -> None:
        self.owner.reload()

    def action_source(self) -> None:
        self.app.run_command(CM_MODELS_SOURCE)  # type: ignore[attr-defined]

    async def _on_click(self, event: events.Click) -> None:
        meta = event.style.meta
        if event.button == 1 and "line" in meta and not meta.get("toggle", False):
            event.prevent_default()
            self.cursor_line = meta["line"]
            if event.chain >= 2:
                self.action_select_cursor()


class SourceList(PickList):
    """Enter (or a double click) on a source chooses it."""

    def select_item(self, item: int) -> None:
        super().select_item(item)
        dialog = next((a for a in self.ancestors if isinstance(a, SourceDialog)), None)
        if dialog is not None:
            dialog.end_modal(Command.OK)


class SourceDialog(Dialog):
    """Where Window > Odoo models reads the models: the folder, an instance, or both compared."""

    DEFAULT_CSS = """
    SourceDialog { width: 80; height: 18; }
    SourceDialog .ms-list { height: 1fr; }
    """

    def __init__(self, choices: list[tuple[str, str | None]], rows: list[str], selected: int = 0) -> None:
        super().__init__(title=_("Odoo models source"))
        self.choices = choices
        self.list = SourceList(rows)
        self.selected = selected
        self.chosen: tuple[str, str | None] | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("~R~ead the models from"), link=self.list)
        with Vertical(classes="ms-list"):
            yield self.list
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~O~K"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        if 0 < self.selected < len(self.choices):
            self.list.focus_item(self.selected)
        self.call_after_refresh(self.list.focus)

    def valid(self, command: Command) -> bool:
        if command == Command.OK:
            index = self.list.focused
            self.chosen = self.choices[index] if 0 <= index < len(self.choices) else None
            return self.chosen is not None
        return True


class ModelsWindow(_TVWindow):
    """The models of ``root``; ``scan`` once read (None while reading). With an instance chosen, ``live``
    once read, and ``comparison`` when both are shown."""

    HINT = _("Enter source · Right unfold: fields, extenders, relations · type to filter · Ctrl+R read again"
             " · Ctrl+E source: folder or instance")

    def __init__(self, root: Path, number: int = 0) -> None:
        self.root = root
        self.models_tree = ModelsTree(self)
        self.scan: ModelScan | None = None
        self.error: str | None = None
        self.source = FOLDER            # FOLDER, BOTH (compared) or INSTANCE
        self.instance: str | None = None
        self.live: LiveIndex | None = None
        self.live_problem: Problem | None = None
        self.comparison: Comparison | None = None
        super().__init__(_("Models"), number=number)

    def compose_content(self) -> ComposeResult:
        yield Filtered(self.models_tree)

    def on_mount(self) -> None:
        super().on_mount()
        self.reload()

    @property
    def index(self) -> ModelIndex | None:
        return self.scan.index if self.scan is not None and self.source != INSTANCE else None

    def use(self, source: str, instance: str | None = None) -> None:
        """Read the models from the folder, an instance (``INSTANCE``) or both (``BOTH``)."""
        self.source, self.instance = (FOLDER, None) if source == FOLDER or not instance else (source, instance)
        self.reload()

    def reload(self) -> None:
        self.models_tree.clear()
        self.live, self.live_problem, self.comparison = None, None, None
        if self.source == FOLDER or self.scan is None or self.source == INSTANCE:
            self.scan = None
        if self.source == INSTANCE:
            what = _("(reading the models of instance {name}...)").format(name=self.instance)
        else:
            what = _("(reading the models of {folder}...)").format(folder=self.root.name)
        self.models_tree.root.add_leaf(what, Row("note", ""))
        self.run_worker(self._read(), group="models", exclusive=True)

    async def _read(self) -> None:
        busy = getattr(self.app, "busy", None)
        found = self.scan
        if self.source != INSTANCE:
            try:
                if busy is not None:
                    with busy(_("Reading the models")):
                        found = await asyncio.to_thread(scan_models, self.root)
                else:
                    found = await asyncio.to_thread(scan_models, self.root)
            except Exception as exc:  # noqa: BLE001 - a view: the window says why it is empty
                self.error = str(exc)
                self.show_index(None)
                return
        if self.source != FOLDER and self.instance is not None:
            await self._read_live()
        if self.is_attached:
            self.show_index(found)

    async def _read_live(self) -> None:
        inspector = self.app.inspector()  # type: ignore[attr-defined]
        if inspector is None:
            self.live_problem = Problem(ErrorCode.INVALID_SETTINGS, _("the settings could not be read: Instances > "
                                                                      "Workspace"), instance=self.instance)
            return
        busy = getattr(self.app, "busy", None)
        if busy is not None:
            with busy(_("Reading the models of {name}").format(name=self.instance)):
                outcome = await read_index(inspector, self.instance)
        else:
            outcome = await read_index(inspector, self.instance)
        if outcome.ok:
            self.live = outcome.value
        else:
            self.live_problem = outcome.problems[0]

    # ------------------------------------------------------------ the tree
    def show_index(self, found: ModelScan | None) -> None:
        self.scan = found
        tree = self.models_tree
        tree.clear()
        if self.source == INSTANCE:
            self._show_live()
        else:
            self._show_folder()
        tree._tree_lines  # noqa: B018 - the lines are rebuilt lazily
        if tree.cursor_line < 0 and tree.last_line >= 0:
            tree.cursor_line = 0

    def _show_folder(self) -> None:
        tree = self.models_tree
        index = self.index
        if index is None:
            tree.root.add_leaf(_("(the models could not be read: {error})").format(error=self.error or "?"),
                               Row("note", ""))
            return
        compared = self.source == BOTH
        if compared:
            denied = self.live_problem is not None and self.live_problem.code is ErrorCode.ACCESS_DENIED
            self.comparison = compare_models(index, self.live, denied=denied) \
                if self.live is not None or denied else None
        modules = index.by_module()
        if not modules:
            tree.root.add_leaf(_("(no Odoo models in {folder})").format(folder=self.root.name), Row("note", ""))
        for module, (defined, extended) in modules.items():
            label = _("{module}  {defined} defined, {extended} extended").format(
                module=module, defined=len(defined), extended=len(extended))
            state = self.live.module_state(module) if compared and self.live is not None else None
            if state:
                label += " · " + _("in the instance: {state}").format(
                    state=_("not on the server") if state == "unknown" else _(state))
            node = tree.root.add(label, Row("module", module), expand=len(modules) == 1)
            for model in (defined + extended)[:MAX_ROWS]:
                kind = "model" if model in defined else "extended"
                decl = next((d for d in model.declarations if d.module == module), model.declarations[0])
                text = model.name + (f"  {model.description}" if model.description and kind == "model" else "")
                if kind == "extended":
                    text += "  " + _("(extends)")
                row = self._at(Row(kind, f"{model.name} {model.description or ''}", model.name,
                                   name=decl.class_name), decl.path, decl.line, decl.column)
                text += self._mark_model(row, model.name)
                node.add(text, row, allow_expand=True)
            if len(defined) + len(extended) > MAX_ROWS:
                node.add_leaf(_("... and {n} more").format(n=len(defined) + len(extended) - MAX_ROWS),
                              Row("note", ""))
        if compared:
            self._show_instance_only()
        summary = self._summary(index)
        tree.root.add_leaf(summary, Row("note", summary))
        if compared:
            line = self._live_summary()
            tree.root.add_leaf(line, Row("note", line))
        self.title = _("Models: {folder}").format(folder=self.root.name) + (
            " · " + _("compared with {name}").format(name=self.instance) if compared else "")

    def _mark_model(self, row: Row, name: str) -> str:
        if self.comparison is None:
            return ""
        diff = self.comparison.models.get(name)
        if diff is None:
            return ""
        row.presence = diff.presence
        row.mark = mark(diff.presence, diff.reason)
        return row.mark

    def _show_instance_only(self) -> None:
        """Compared: the instance's models no addon of the folder declares, by the modules that own them."""
        if self.live is None or self.comparison is None:
            return
        only = set(self.comparison.names(Presence.INSTANCE_ONLY))
        if not only:
            return
        group = self.models_tree.root.add(_("Only in the instance: {n} models").format(n=len(only)),
                                          Row("group", "only in the instance"))
        self._live_modules(group, {m: [x for x in models if x.name in only]
                                   for m, models in self.live.by_module().items()})

    def _live_modules(self, parent, modules: dict) -> None:
        for module, models in modules.items():
            if not models:
                continue
            label = _("{module}  {n} models").format(module=module or _("(no module)"), n=len(models))
            node = parent.add(label, Row("module", module or NO_MODULE), expand=len(modules) == 1)
            for model in models[:MAX_ROWS]:
                kind = "" if model.kind == "model" else f"  ({model.kind})"
                row = Row("model", f"{model.name} {model.description or ''}", model.name, live=True)
                text = f"{model.name}  {model.description or ''}{kind}"
                if self.source == BOTH:
                    text += self._mark_model(row, model.name)
                node.add(text, row, allow_expand=True)
            if len(models) > MAX_ROWS:
                node.add_leaf(_("... and {n} more").format(n=len(models) - MAX_ROWS), Row("note", ""))

    def _show_live(self) -> None:
        tree = self.models_tree
        if self.live is None:
            problem = self.live_problem
            text = f"{problem.code.value}: {problem.message}" if problem is not None else "?"
            tree.root.add_leaf(_("(the models of instance {name} could not be read: {error})").format(
                name=self.instance, error=text), Row("note", ""))
            return
        modules = self.live.by_module()
        if not modules:
            tree.root.add_leaf(_("(no models)"), Row("note", ""))
        self._live_modules(tree.root, modules)
        line = self._live_summary()
        tree.root.add_leaf(line, Row("note", line))
        self.title = _("Models: instance {name}").format(name=self.instance)

    def _live_summary(self) -> str:
        live = self.live
        if live is None:
            problem = self.live_problem
            error = f"{problem.code.value}: {problem.message}" if problem is not None else "?"
            return _("Instance {name}: its models could not be read ({error})").format(name=self.instance,
                                                                                       error=error)
        text = _("Instance {name}: {n} models, as user {user} through route {route}").format(
            name=live.instance, n=len(live.models), user=live.user_id if live.user_id is not None else "?",
            route=live.route)
        if self.comparison is not None:
            counts = self.comparison.counts()
            text += " · " + _("{both} in both, {source} only in the source, {instance} only in the instance, "
                              "{denied} denied").format(both=counts[Presence.BOTH],
                                                         source=counts[Presence.SOURCE_ONLY],
                                                         instance=counts[Presence.INSTANCE_ONLY],
                                                         denied=counts[Presence.DENIED])
        if live.truncated:
            text += " · " + _("partial: a bound was reached")
        if not live.owners_known:
            text += " · " + _("owning modules not readable")
        return text

    def _summary(self, index: ModelIndex) -> str:
        defined = sum(1 for m in index.models.values() if m.defined)
        text = _("{defined} models, {extended} only extended, {unresolved} unresolved").format(
            defined=defined, extended=len(index.models) - defined, unresolved=len(index.unresolved))
        if self.scan is not None:
            text += _(" · read in {seconds:.1f} s").format(seconds=self.scan.seconds)
        if index.truncated:
            text += " · " + _("partial: a bound was reached")
        return text

    def _at(self, row: Row, relative: str, line: int, column: int = 0) -> Row:
        row.path = self.scan.source(relative) if self.scan is not None else None
        row.line, row.column = line, column
        return row

    def on_tree_node_expanded(self, event: Tree.NodeExpanded) -> None:
        row: Row | None = event.node.data
        if row is None or row.loaded or row.model is None:
            return
        if row.kind in ("model", "extended"):
            row.loaded = True
            if row.live or self.source == INSTANCE:
                self._unfold_live(event.node, row.model)
            elif self.source == BOTH:
                self._unfold_compared(event.node, row.model)
            else:
                self._fill_model(event.node, row.model)
        elif row.kind == "relation" and row.depth < MAX_DEPTH:
            row.loaded = True
            self._fill_relations(event.node, row.model, row.depth + 1)

    # ------------------------------------------------------------ live fields, one model at a time
    def _live_fields(self, name: str) -> LiveFields | None:
        return self.live.fields.get(name) if self.live is not None else None

    def _unfold_live(self, node, name: str) -> None:
        if self._live_fields(name) is not None:
            self._fill_live(node, name)
            return
        node.remove_children()
        node.add_leaf(_("(reading the fields of {model} from {name}...)").format(model=name, name=self.instance),
                      Row("note", ""))
        self.run_worker(self._fetch(node, name, self._fill_live), group=f"fields {name}")

    def _unfold_compared(self, node, name: str) -> None:
        presence = self.comparison.presence(name) if self.comparison is not None else Presence.UNKNOWN
        if self.live is None or presence in (Presence.SOURCE_ONLY, Presence.DENIED) \
                or self._live_fields(name) is not None:
            self._fill_model(node, name)
            return
        self._fill_model(node, name)
        node.add_leaf(_("(reading the fields of {model} from {name}...)").format(model=name, name=self.instance),
                      Row("note", ""))
        self.run_worker(self._fetch(node, name, self._fill_model), group=f"fields {name}")

    async def _fetch(self, node, name: str, fill) -> None:
        live = self.live
        inspector = self.app.inspector()  # type: ignore[attr-defined]
        if live is None or inspector is None:
            return
        fields = await read_fields(inspector, live.instance, name, live.route or None)
        live.fields[name] = fields
        if self.live is live and self.is_attached and node.tree is self.models_tree:
            try:
                fill(node, name)
            except Exception:  # noqa: BLE001 - the node went with a reload meanwhile
                pass

    def _fill_live(self, node, name: str) -> None:
        node.remove_children()
        model = self.live.models.get(name) if self.live is not None else None
        fields = self._live_fields(name)
        if model is not None:
            owners = ", ".join(model.modules or ()) or _("(not readable)")
            node.add_leaf(f"{model.kind} · " + _("in {modules}").format(modules=owners), Row("note", owners))
        if fields is None:
            return
        if fields.status is not Status.LOADED:
            label = {Status.DENIED: _("denied"), Status.MISSING: _("not in the instance")}.get(fields.status, "")
            node.add_leaf(f"{label} {fields.message}".strip(), Row("note", fields.message))
            return
        diffs = {d.name: d for d in compare_fields(self.index, name, fields, self.live)} \
            if self.source == BOTH else {}
        group = node.add(_("Fields ({n})").format(n=len(fields.fields)), Row("group", "fields"))
        for f in list(fields.fields.values())[:MAX_ROWS]:
            owners = f"  [{', '.join(f.modules)}]" if f.modules else ""
            row = Row("field", f"{f.name} {f.type}", name, name=f.name)
            text = f"{f.name}: {f.describe()}  {f.string or ''}{owners}"
            diff = diffs.get(f.name)
            if diff is not None:
                row.presence, row.mark = diff.presence, mark(diff.presence, diff.reason, diff.differs)
                text += row.mark
            group.add_leaf(text, row)
        if len(fields.fields) > MAX_ROWS or fields.truncated:
            group.add_leaf(_("... and more"), Row("note", ""))
        relations = [f for f in fields.fields.values() if f.relation]
        group = node.add(_("Relations ({n})").format(n=len(relations)), Row("group", "relations"))
        for f in relations[:MAX_ROWS]:
            group.add_leaf(f"{f.name} → {f.relation}  [{f.type}]", Row("relation", f"{f.name} {f.relation}",
                                                                      f.relation, name=f.name, depth=MAX_DEPTH))

    def _fill_model(self, node, name: str) -> None:
        index = self.index
        model = index.get(name) if index is not None else None
        if model is None:
            return
        node.remove_children()
        compared = self.source == BOTH and self.comparison is not None
        diffs: dict[str, FieldDiff] = {}
        if compared:
            presence = self.comparison.presence(name)
            fields = self._live_fields(name)
            if presence is Presence.SOURCE_ONLY:
                fields = LiveFields(name, Status.MISSING)
            elif presence is Presence.DENIED:
                fields = LiveFields(name, Status.DENIED, message=self.comparison.models[name].reason)
            diffs = {d.name: d for d in compare_fields(index, name, fields, self.live)}
        definition = model.definition
        where = _("defined in {module}").format(module=definition.module) if definition is not None \
            else _("not defined in the scanned addons: only extended")
        node.add_leaf(f"{model.kind} · {where}", Row("note", where))
        entries = model.fields()
        fields_group = node.add(_("Fields ({n})").format(n=len(entries)), Row("group", "fields"))
        for entry in entries[:MAX_ROWS]:
            f = entry.field
            row = self._at(Row("field", f"{f.name} {f.type}", name, name=f.name), entry.decl.path, f.line, f.column)
            fields_group.add_leaf(f"{f.name}: {f.describe()}  [{entry.decl.module}]" + self._mark_field(row, diffs),
                                  row)
        inherited = index.inherited_fields(name)
        if inherited:
            group = node.add(_("From parents ({n})").format(n=len(inherited)), Row("group", "parents"))
            for parent, entry in inherited[:MAX_ROWS]:
                f = entry.field
                row = self._at(Row("field", f"{f.name} {f.type}", parent, name=f.name), entry.decl.path, f.line,
                               f.column)
                group.add_leaf(f"{f.name}: {f.describe()}  [{parent}]" + self._mark_field(row, diffs), row)
        only = [d for d in diffs.values() if d.presence is Presence.INSTANCE_ONLY]
        if only:
            group = node.add(_("Only in the instance ({n})").format(n=len(only)), Row("group", "only in the instance"))
            for diff in only[:MAX_ROWS]:
                f = diff.live
                row = Row("field", f"{f.name} {f.type}", name, name=f.name, presence=diff.presence,
                          mark=mark(diff.presence, diff.reason))
                group.add_leaf(f"{f.name}: {f.describe()}  {f.string or ''}{row.mark}", row)
        live_fields = self._live_fields(name) if compared else None
        if live_fields is not None and live_fields.status in (Status.DENIED, Status.FAILED, Status.MISSING):
            node.add_leaf(f"{live_fields.status.value}: {live_fields.message}", Row("note", live_fields.message))
        extensions = model.extensions
        group = node.add(_("Extended by ({n})").format(n=len(extensions)), Row("group", "extended by"))
        for decl in extensions[:MAX_ROWS]:
            group.add_leaf(f"{decl.module}  {decl.where}",
                           self._at(Row("extension", decl.module, name, name=decl.class_name), decl.path,
                                    decl.line, decl.column))
        relations = node.add(_("Relations"), Row("group", "relations"))
        self._fill_relations(relations, name, 1)
        incoming = [e for e in index.edges_from(name, incoming=True, limit=MAX_ROWS + 400) if e.incoming]
        if incoming:
            group = node.add(_("Referenced by ({n})").format(n=len(incoming)), Row("group", "referenced by"))
            for edge in incoming[:MAX_ROWS]:
                group.add_leaf(f"{edge.source}.{edge.label}  [{edge.kind}]",
                               self._at(Row("incoming", edge.source, edge.source, name=edge.label), edge.path,
                                        edge.line))
        doubts = [u for u in index.unresolved if u.name == name or u.detail.startswith(f"{name}.")
                  or u.detail.endswith(f"({name})")]
        if doubts:
            group = node.add(_("Unresolved ({n})").format(n=len(doubts)), Row("group", "unresolved"))
            for item in doubts[:MAX_ROWS]:
                group.add_leaf(f"{_WHY.get(item.why, item.why.value)}: {item.name}  {item.detail}  [{item.module}]",
                               self._at(Row("unresolved", item.name, name), item.path, item.line))

    @staticmethod
    def _mark_field(row: Row, diffs: dict[str, FieldDiff]) -> str:
        diff = diffs.get(row.name)
        if diff is None:
            return ""
        row.presence = diff.presence
        row.mark = mark(diff.presence, diff.reason, diff.differs)
        return row.mark

    def _fill_relations(self, node, name: str, depth: int) -> None:
        index = self.index
        if index is None:
            return
        node.remove_children()
        edges = [e for e in index.edges_from(name, limit=MAX_ROWS + 1)]
        if not edges:
            node.add_leaf(_("(no relations)"), Row("note", ""))
        for edge in edges[:MAX_ROWS]:
            node.add(self._edge_text(index, edge),
                     self._at(Row("relation", f"{edge.label} {edge.target}", edge.target, name=edge.label,
                                  depth=depth), edge.path, edge.line),
                     allow_expand=depth < MAX_DEPTH and edge.target in index.models)
        if len(edges) > MAX_ROWS:
            node.add_leaf(_("... and more"), Row("note", ""))

    @staticmethod
    def _edge_text(index: ModelIndex, edge: Edge) -> str:
        target = index.get(edge.target)
        missing = "" if target is not None and target.defined else "  " + _("(not defined here)")
        return f"{edge.label} → {edge.target}  [{edge.kind}]{missing}"

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        event.stop()
        row: Row | None = event.node.data
        if row is None or row.path is None or row.line <= 0:
            if event.node.allow_expand:
                event.node.toggle()
            return
        symbol = Symbol("field", row.name or "", "", row.line - 1, row.column, row.line - 1)
        self.app.open_at(row.path, symbol)  # type: ignore[attr-defined]

    @property
    def lines(self) -> list[str]:
        """The rows as plain text, indented by depth (for tests)."""
        return ["  " * (len(line.path) - 1) + str(line.path[-1].label) for line in self.models_tree._tree_lines]


_WHY = {Why.UNDEFINED_MODEL: _("extends a model no scanned addon defines"),
        Why.UNDEFINED_PARENT: _("parent not defined here"), Why.UNDEFINED_COMODEL: _("comodel not defined here"),
        Why.UNDEFINED_DELEGATE: _("_inherits target not defined here"),
        Why.DYNAMIC: _("computed when imported"), Why.NO_NAME: _("no _name nor _inherit")}


class ModelsMixin:
    """Window > Models (mixed into the app)."""

    def models_window(self) -> ModelsWindow | None:
        return next((w for w in self.windows() if isinstance(w, ModelsWindow)), None)  # type: ignore[attr-defined]

    def show_models(self) -> ModelsWindow | None:
        folder = self.folder  # type: ignore[attr-defined]
        if folder is None:
            self.notify(_("Open a folder of addons first (Ctrl+O)"), severity="warning")  # type: ignore[attr-defined]
            return None
        window = self.models_window()
        if window is not None and window.root != folder:
            window.close()
            window = None
        if window is None:
            window = ModelsWindow(folder, number=self.free_number())  # type: ignore[attr-defined]
            self.insert_in_editor_area(window)  # type: ignore[attr-defined]
        else:
            self.raise_window(window)  # type: ignore[attr-defined]
        self.call_after_refresh(window.models_tree.focus)  # type: ignore[attr-defined]
        return window

    async def choose_models_source(self) -> ModelsWindow | None:
        """Ctrl+E: the folder, or an instance of the workspace with a JSON-2 route (alone or compared)."""
        window = self.models_window() or self.show_models()
        if window is None:
            return None
        self.load_workspace()  # type: ignore[attr-defined]
        inspector = self.inspector()  # type: ignore[attr-defined]
        names = json2_instances(inspector) if inspector is not None else []
        if not names:
            await self.run_dialog(information(_("Odoo models source"), _(  # type: ignore[attr-defined]
                "No instance of this workspace has a JSON-2 route: Instances > Manage connections adds one.")))
            return window
        choices: list[tuple[str, str | None]] = [(FOLDER, None)]
        rows = [_("The folder {folder}, from the source").format(folder=window.root.name)]
        for name in names:
            label = inspector.opened.workspace.instances[name].label or ""
            choices += [(BOTH, name), (INSTANCE, name)]
            rows += [_("{name}: compared with the folder  {label}").format(name=name, label=label).rstrip(),
                     _("{name}: the instance only").format(name=name)]
        current = (window.source, window.instance)
        dialog = SourceDialog(choices, rows, choices.index(current) if current in choices else 0)
        if await self.run_dialog(dialog) != Command.OK or dialog.chosen is None:  # type: ignore[attr-defined]
            return window
        window.use(*dialog.chosen)
        self.raise_window(window)  # type: ignore[attr-defined]
        self.call_after_refresh(window.models_tree.focus)  # type: ignore[attr-defined]
        return window
