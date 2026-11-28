# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/windows.py (ProjectTree: FileEntry, MemberEntry,
# _populate_node, fill_members, _add_members, the unfold/fold actions and the member selection),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Python files only unfold, through turbodoo.core.pysymbols instead of Divide's outlines; no
# file operations, drag and drop, git marks, filter or folder watching; Turbodoo's own labels.
"""Explorer: the folder the user opened, as a tree; a Python file unfolds into its symbols.

- Enter (or a double click) on a file opens it; on a folder, opens or closes it.
- Right (or Space, or a click on ►) unfolds a folder or a Python file; Left folds it,
  or goes up to what holds the row.
- Enter on a class, a method or a field opens its file at that line.

A file's symbols come from its open editor when it has one (unsaved changes
included), else from the disk.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.message import Message
from textual.widgets import DirectoryTree
from textual.widgets._directory_tree import DirEntry
from textual_vision.constants import OptionFlag, WindowFlag
from textual_vision.frame import Frame
from textual_vision.group import TVViewMixin
from textual_vision.window import Window

from turbodoo.core.pysymbols import ICONS, Symbol
from turbodoo.core.pysymbols import outline as python_outline
from turbodoo.i18n import _
from turbodoo.services.files import FileProblem, read_source

HIDDEN_NAMES = {".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache",
                ".mypy_cache", ".ruff_cache", ".idea", ".tox", ".eggs"}
HIDDEN_SUFFIXES = (".pyc", ".pyo", ".swp")
TOGGLE = Style(meta={"toggle": True})  # a click on it folds or unfolds, as on a folder's arrow
KIND_COLOURS = {"model": "#55FFFF", "transient": "#55FFFF", "abstract": "#55FFFF", "class": "#55FFFF",
                "method": "#FFFF55", "function": "#FFFF55", "field": "#55FF55", "attribute": "#FF55FF"}


def shown_in_explorer(path: Path) -> bool:
    return path.name not in HIDDEN_NAMES and not path.name.endswith(HIDDEN_SUFFIXES) and not (
        path.name.startswith(".") and path.name not in (".gitignore", ".pre-commit-config.yaml"))


def symbol_text(symbol: Symbol, base: Style | None = None) -> Text:
    """``M SaleOrder [sale.order]``: the kind's letter in its colour, then the label."""
    letter = ICONS.get(symbol.kind, "-")
    return Text.assemble((letter, Style(color=KIND_COLOURS.get(symbol.kind), bold=True)), " ", symbol.label,
                         style=base or Style())


@dataclass
class FileEntry(DirEntry):
    """A Python file the Explorer can unfold into its symbols."""


@dataclass
class MemberEntry(DirEntry):
    """A symbol of a file: ``path`` is the file."""

    symbol: Symbol | None = None


class ExplorerTree(DirectoryTree, TVViewMixin):
    ICON_NODE = "► "  # Turbo Vision's own glyphs (CP437), single width
    ICON_NODE_EXPANDED = "▼ "
    ICON_FILE = "  "
    BINDINGS = [
        Binding("right", "unfold", "Unfold", show=False),
        Binding("left", "fold", "Fold", show=False),
        Binding("space", "toggle_node", "Fold or unfold", show=False),
    ]
    DEFAULT_CSS = """
    ExplorerTree { background: $window-content-background; color: #AAAAAA; padding: 0; scrollbar-size: 1 1; }
    ExplorerTree > .directory-tree--folder { color: #FFFFFF; text-style: none; }
    ExplorerTree > .directory-tree--extension { text-style: none; }
    ExplorerTree > .directory-tree--file { color: #AAAAAA; }
    ExplorerTree > .tree--guides, ExplorerTree > .tree--guides-hover, ExplorerTree > .tree--guides-selected {
        color: #00AAAA;
    }
    ExplorerTree > .tree--cursor, ExplorerTree:focus > .tree--cursor {
        color: #000000; background: #00AAAA; text-style: none;
    }
    ExplorerTree > .tree--highlight, ExplorerTree > .tree--highlight-line { background: $window-content-background; }
    """

    class MemberSelected(Message):
        """Enter on a symbol: open its file there."""

        def __init__(self, tree: "ExplorerTree", path: Path, symbol: Symbol) -> None:
            super().__init__()
            self.explorer_tree, self.path, self.symbol = tree, path, symbol

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.tv_options = OptionFlag.SELECTABLE
        self.auto_expand = False  # Enter opens a file; a folder toggles in _on_tree_node_selected
        self.guide_depth = 2  # a narrow window: names before guides

    def filter_paths(self, paths):
        return [p for p in paths if shown_in_explorer(p)]

    def render_label(self, node, base_style, style):
        data = node.data
        if isinstance(data, MemberEntry) and data.symbol is not None:
            prefix = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE) if node.allow_expand else "  "
            label = symbol_text(data.symbol)
            if self.cursor_node is node:
                label.stylize(style)  # the bar: one colour from end to end
            return Text.assemble((prefix, base_style), label)
        if isinstance(data, FileEntry):
            # a file that unfolds: drawn as a file, with its ► / ▼ where a file has its blank mark
            node._allow_expand = False
            try:
                text = super().render_label(node, base_style, style)
            finally:
                node._allow_expand = True
            arrow = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE)[0]
            return Text.assemble((arrow, base_style + TOGGLE + style), text[1:])
        return super().render_label(node, base_style, style)

    # ------------------------------------------------------------ members
    def _populate_node(self, node, content) -> None:
        if isinstance(node.data, FileEntry):  # reloaded while unfolded: its symbols again
            self.fill_members(node)
            return
        if isinstance(node.data, MemberEntry):
            node.expand()
            return
        node.remove_children()
        for path in content:
            folder = self._safe_is_dir(path)
            unfolds = not folder and path.suffix == ".py"
            node.add(path.name, data=FileEntry(path) if unfolds else DirEntry(path), allow_expand=folder or unfolds)
        node.expand()

    def fill_members(self, node) -> None:
        """The symbols of the file of ``node``: from its open editor (unsaved changes too), else from disk."""
        path = node.data.path
        opened: set[tuple[str, ...]] = set()  # the symbols unfolded now stay so
        stack = [(child, ()) for child in node.children]
        while stack:
            child, above = stack.pop()
            if isinstance(child.data, MemberEntry) and child.data.symbol is not None:
                here = above + (child.data.symbol.key,)
                if child.is_expanded:
                    opened.add(here)
                    stack.extend((c, here) for c in child.children)
        node.remove_children()
        text = self.app.open_text(path) if hasattr(self.app, "open_text") else None  # type: ignore[attr-defined]
        if text is None:
            try:
                text = read_source(path).text
            except FileProblem:
                text = None
        symbols = python_outline(text).symbols if text is not None else []
        node.data.loaded = True
        self._add_members(node, symbols, path, opened, ())

    def _add_members(self, parent, symbols, path, opened, above) -> None:
        for symbol in symbols:
            here = above + (symbol.key,)
            child = parent.add(symbol.label, data=MemberEntry(path, symbol=symbol), allow_expand=bool(symbol.children),
                               expand=here in opened or len(symbols) == 1)  # a lone class opens at once
            self._add_members(child, symbol.children, path, opened, here)

    def refresh_members(self, path: Path) -> None:
        """``path`` changed (saved, or edited in its editor): an unfolded file shows its symbols as they are now."""
        unfolded = [node for node in list(self._tree_nodes.values())  # filling a node changes the tree
                    if isinstance(node.data, FileEntry) and node.data.path == path and node.is_expanded]
        for node in unfolded:
            self.fill_members(node)

    async def _on_tree_node_expanded(self, event) -> None:
        data = event.node.data
        if isinstance(data, (FileEntry, MemberEntry)):
            event.stop()
            event.prevent_default()  # not DirectoryTree's: it would open the file
            if isinstance(data, FileEntry):
                self.fill_members(event.node)

    async def _on_tree_node_selected(self, event) -> None:
        data = event.node.data
        if isinstance(data, MemberEntry) and data.symbol is not None:
            event.stop()
            event.prevent_default()
            self.post_message(self.MemberSelected(self, data.path, data.symbol))
        elif data is not None and type(data) is DirEntry and event.node.allow_expand:
            event.stop()
            event.prevent_default()
            event.node.toggle()  # a folder opens and closes; Enter on a file opens the file only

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

    async def _on_click(self, event: events.Click) -> None:
        # a click puts the bar on a row, a double click opens it; a click on ► / ▼ folds
        meta = event.style.meta
        if event.button == 1 and "line" in meta and not meta.get("toggle", False):
            event.prevent_default()
            self.cursor_line = meta["line"]
            if event.chain >= 2:
                self.action_select_cursor()


class ExplorerWindow(Window):
    """Window > Explorer: the open folder."""

    DEFAULT_CSS = """
    ExplorerWindow > .tv-window-content { margin: 1 1 1 1; }
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.explorer_tree = ExplorerTree(root)
        super().__init__(title=_("Explorer: {name}").format(name=root.name or str(root)),
                         flags=WindowFlag.MOVE | WindowFlag.CLOSE | WindowFlag.ZOOM | WindowFlag.GROW)

    def compose(self) -> ComposeResult:
        yield Frame(title=self.title, flags=self.window_flags, active=True)
        with Container(classes="tv-window-content"):
            yield self.explorer_tree
