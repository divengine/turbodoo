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
from textual.widgets import Tree
from textual_vision.constants import Command, OptionFlag
from textual_vision.group import TVViewMixin
from turboframe.ui.filter import Filtered, FilteredTree
from turboframe.ui.windows import _TVWindow

from turbodoo.core.models import MAX_DEPTH, Edge, ModelIndex, Why
from turbodoo.core.pysymbols import Symbol
from turbodoo.i18n import _
from turbodoo.services.models import ModelScan, scan_models
from turbodoo.tui import themes

CM_MODELS = Command.USER + 440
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


LETTERS = {"module": ("#", "yellow"), "model": ("M", "lightcyan"), "extended": ("E", "lightcyan"),
           "field": ("F", "lightgreen"), "extension": ("E", "lightmagenta"), "relation": ("R", "lightgreen"),
           "incoming": ("←", "lightgreen"), "parent": ("P", "lightmagenta"), "unresolved": ("?", "lightred"),
           "group": (" ", "lightgray"), "note": (" ", "lightgray")}


class ModelsTree(FilteredTree, Tree[Row], TVViewMixin):
    ICON_NODE = "► "
    ICON_NODE_EXPANDED = "▼ "
    BINDINGS = [
        Binding("right", "unfold", "Unfold", show=False),
        Binding("left", "fold", "Fold", show=False),
        Binding("space", "toggle_node", "Fold or unfold", show=False),
        Binding("ctrl+r", "reload", "Read again", show=False),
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

    async def _on_click(self, event: events.Click) -> None:
        meta = event.style.meta
        if event.button == 1 and "line" in meta and not meta.get("toggle", False):
            event.prevent_default()
            self.cursor_line = meta["line"]
            if event.chain >= 2:
                self.action_select_cursor()


class ModelsWindow(_TVWindow):
    """The models of ``root``; ``scan`` once read (None while reading)."""

    HINT = _("Enter source · Right unfold: fields, extenders, relations · type to filter · Ctrl+R read again")

    def __init__(self, root: Path, number: int = 0) -> None:
        self.root = root
        self.models_tree = ModelsTree(self)
        self.scan: ModelScan | None = None
        self.error: str | None = None
        super().__init__(_("Models"), number=number)

    def compose_content(self) -> ComposeResult:
        yield Filtered(self.models_tree)

    def on_mount(self) -> None:
        super().on_mount()
        self.reload()

    @property
    def index(self) -> ModelIndex | None:
        return self.scan.index if self.scan is not None else None

    def reload(self) -> None:
        self.scan = None
        self.models_tree.clear()
        self.models_tree.root.add_leaf(_("(reading the models of {folder}...)").format(folder=self.root.name),
                                Row("note", ""))
        self.run_worker(self._read(), group="models", exclusive=True)

    async def _read(self) -> None:
        busy = getattr(self.app, "busy", None)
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
        if self.is_attached:
            self.show_index(found)

    # ------------------------------------------------------------ the tree
    def show_index(self, found: ModelScan | None) -> None:
        self.scan = found
        tree = self.models_tree
        tree.clear()
        index = self.index
        if index is None:
            tree.root.add_leaf(_("(the models could not be read: {error})").format(error=self.error or "?"),
                               Row("note", ""))
            return
        modules = index.by_module()
        if not modules:
            tree.root.add_leaf(_("(no Odoo models in {folder})").format(folder=self.root.name), Row("note", ""))
        for module, (defined, extended) in modules.items():
            label = _("{module}  {defined} defined, {extended} extended").format(
                module=module, defined=len(defined), extended=len(extended))
            node = tree.root.add(label, Row("module", module), expand=len(modules) == 1)
            for model in (defined + extended)[:MAX_ROWS]:
                kind = "model" if model in defined else "extended"
                decl = next((d for d in model.declarations if d.module == module), model.declarations[0])
                text = model.name + (f"  {model.description}" if model.description and kind == "model" else "")
                if kind == "extended":
                    text += "  " + _("(extends)")
                node.add(text, self._at(Row(kind, f"{model.name} {model.description or ''}", model.name,
                                            name=decl.class_name), decl.path, decl.line, decl.column),
                         allow_expand=True)
            if len(defined) + len(extended) > MAX_ROWS:
                node.add_leaf(_("... and {n} more").format(n=len(defined) + len(extended) - MAX_ROWS),
                              Row("note", ""))
        summary = self._summary(index)
        tree.root.add_leaf(summary, Row("note", summary))
        self.title = _("Models: {folder}").format(folder=self.root.name)
        tree._tree_lines  # noqa: B018 - the lines are rebuilt lazily
        if tree.cursor_line < 0 and tree.last_line >= 0:
            tree.cursor_line = 0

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
            self._fill_model(event.node, row.model)
        elif row.kind == "relation" and row.depth < MAX_DEPTH:
            row.loaded = True
            self._fill_relations(event.node, row.model, row.depth + 1)

    def _fill_model(self, node, name: str) -> None:
        index = self.index
        model = index.get(name) if index is not None else None
        if model is None:
            return
        node.remove_children()
        definition = model.definition
        where = _("defined in {module}").format(module=definition.module) if definition is not None \
            else _("not defined in the scanned addons: only extended")
        node.add_leaf(f"{model.kind} · {where}", Row("note", where))
        entries = model.fields()
        fields = node.add(_("Fields ({n})").format(n=len(entries)), Row("group", "fields"))
        for entry in entries[:MAX_ROWS]:
            f = entry.field
            fields.add_leaf(f"{f.name}: {f.describe()}  [{entry.decl.module}]",
                            self._at(Row("field", f"{f.name} {f.type}", name, name=f.name), entry.decl.path,
                                     f.line, f.column))
        inherited = index.inherited_fields(name)
        if inherited:
            group = node.add(_("From parents ({n})").format(n=len(inherited)), Row("group", "parents"))
            for parent, entry in inherited[:MAX_ROWS]:
                f = entry.field
                group.add_leaf(f"{f.name}: {f.describe()}  [{parent}]",
                               self._at(Row("field", f"{f.name} {f.type}", parent, name=f.name), entry.decl.path,
                                        f.line, f.column))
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
