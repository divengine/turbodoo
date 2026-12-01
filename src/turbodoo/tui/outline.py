# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/outline.py (OutlineTree, OutlineWindow, the folded paths
# kept across edits, the debounced redo of OutlineMixin.follow_outline), ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Python symbols from turbodoo.core.pysymbols, and XML, JavaScript and CSS ones from
# turbodoo.core.websymbols, instead of Divide's per-language outlines; no list filter or palettes; the bar
# follows the editor's cursor; a syntax error keeps the last good outline.
"""Window > Outline: the symbols of the active file, to jump to: a Python file's classes, models, fields and
methods; an XML file's records, views, actions, menus and templates; a JavaScript file's classes, OWL components,
functions and registry additions; a stylesheet's selectors and variables.

Enter (or a double click) goes to the symbol in its editor. Right / Left /
Space fold and unfold. The tree follows the active editor and its edits
(redone once typing pauses), keeping what was folded, and its bar follows the
editor's cursor to the symbol that holds it.
"""

from __future__ import annotations

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.widgets import Tree
from textual.widgets.tree import TreeNode
from textual_vision.constants import OptionFlag
from textual_vision.group import TVViewMixin
from turboframe.ui.windows import _TVWindow

from turbodoo.core.pysymbols import Symbol, innermost
from turbodoo.core.websymbols import outline_for
from turbodoo.i18n import _
from turbodoo.tui.editor import EditorWindow
from turbodoo.tui.explorer import symbol_text

REDO_AFTER = 0.4  # seconds without typing before the outline is redone


def _path(node: TreeNode) -> tuple[str, ...]:
    keys = []
    while node is not None and node.data is not None:
        keys.append(node.data.key)
        node = node.parent
    return tuple(reversed(keys))


class OutlineTree(Tree[Symbol], TVViewMixin):
    ICON_NODE = "► "
    ICON_NODE_EXPANDED = "▼ "
    BINDINGS = [
        Binding("right", "unfold", "Unfold", show=False),
        Binding("left", "fold", "Fold", show=False),
        Binding("space", "toggle_node", "Fold or unfold", show=False),
    ]
    DEFAULT_CSS = """
    OutlineTree { background: $turbodoo-editor-bg; color: $turbodoo-editor-text; padding: 0; scrollbar-size: 1 1; }
    OutlineTree > .tree--guides, OutlineTree > .tree--guides-hover, OutlineTree > .tree--guides-selected {
        color: $turbodoo-editor-gutter;
    }
    OutlineTree > .tree--cursor, OutlineTree:focus > .tree--cursor {
        color: $turbodoo-editor-selection; background: $turbodoo-editor-selection-bg; text-style: none;
    }
    OutlineTree > .tree--highlight, OutlineTree > .tree--highlight-line { background: $turbodoo-editor-bg; }
    """

    def __init__(self) -> None:
        super().__init__("outline")
        self.show_root = False
        self.auto_expand = False  # Enter goes to the symbol; Space and the arrows fold
        self.guide_depth = 2
        self.tv_options = OptionFlag.SELECTABLE

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.repaint())

    def repaint(self) -> None:
        self._invalidate()
        self.refresh()

    def render_label(self, node, base_style, style):
        if node.data is None:  # a note: (no symbols)
            return Text.assemble(("  ", base_style), (str(node.label), base_style + style))
        label = symbol_text(node.data)
        if self.cursor_node is node:
            label.stylize(style)
        prefix = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE) if node.allow_expand else "  "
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

    async def _on_click(self, event: events.Click) -> None:
        # a click puts the bar on a row, a double click goes there; ► ▼ fold
        meta = event.style.meta
        if event.button == 1 and "line" in meta and not meta.get("toggle", False):
            event.prevent_default()
            self.cursor_line = meta["line"]
            if event.chain >= 2:
                self.action_select_cursor()


class OutlineWindow(_TVWindow):
    """The symbols of ``source``; Enter goes to the one under the bar."""

    HINT = _("Enter go there · Space fold · Left Right fold, unfold")

    def __init__(self, number: int = 0) -> None:
        self.outline_tree = OutlineTree()
        self.source: EditorWindow | None = None
        self.symbols: list[Symbol] = []
        self.text: str | None = None   # the text the tree was made from
        self.error: str | None = None  # the text's syntax error, if it has one
        self.folded: set[tuple[str, ...]] = set()  # the paths folded, kept across edits
        super().__init__(_("Outline"), number=number)
        self.tv_options &= ~OptionFlag.TILEABLE  # Window > Tile arranges the editors beside it

    def compose_content(self) -> ComposeResult:
        yield self.outline_tree

    @property
    def lines(self) -> list[str]:
        """The rows as plain text, indented by depth (for tests and screenshots)."""
        out = []
        for line in self.outline_tree._tree_lines:
            node = line.path[-1]
            text = symbol_text(node.data).plain if node.data is not None else str(node.label)
            out.append("  " * (len(line.path) - 1) + text)
        return out

    def load(self, source: EditorWindow | None) -> None:
        tree = self.outline_tree
        keep = _path(tree.cursor_node) if tree.cursor_node is not None else ()
        same = source is not None and source is self.source
        self.source = source
        self.text = source.editor.text if source is not None else None
        result = outline_for(source.path.name, self.text or "") if source is not None else None
        has_outline = result is not None  # Python, XML, JavaScript, CSS or SCSS
        if result is not None:
            self.error = result.error
            if result.error is None or not same:  # a syntax error while typing keeps the last good tree
                self.symbols = result.symbols
            elif same:
                self._set_title(source)
                return
        else:
            self.error, self.symbols = None, []
        self._set_title(source)
        tree.clear()
        if source is None:
            tree.root.add_leaf(_("(no file open)"))
        elif not has_outline:
            tree.root.add_leaf(_("(an outline is shown for Python, XML, JavaScript and CSS files)"))
        elif not self.symbols:
            tree.root.add_leaf(self.error or (_("(no classes or functions)") if source.path.suffix == ".py"
                                              else _("(no symbols)")))
        else:
            self._add(tree.root, self.symbols, ())
        tree._tree_lines  # noqa: B018 - the lines are rebuilt lazily: node.line is -1 until then
        found = self._find(keep) if keep and same else None
        if found is not None:
            tree.move_cursor(found, animate=False)
        elif source is not None:
            self.follow_cursor(source.editor.cursor_location[0])

    def _set_title(self, source: EditorWindow | None) -> None:
        name = source.path.name if source is not None else ""
        title = _("Outline: {name}").format(name=name) if name else _("Outline")
        if len(title) > 26:  # the frame keeps room for its icons
            title = name if len(name) <= 26 else name[:23] + "..."
        problem = self.error
        if problem is not None and not problem.startswith("too large"):
            problem = f"syntax error, {problem}"
        self.title = f"{title} ({problem})" if problem else title

    def _add(self, parent: TreeNode, symbols: list[Symbol], path: tuple[str, ...]) -> None:
        for symbol in symbols:
            here = path + (symbol.key,)
            if symbol.children:
                branch = parent.add(symbol.label, symbol, expand=here not in self.folded)
                self._add(branch, symbol.children, here)
            else:
                parent.add_leaf(symbol.label, symbol)

    def _find(self, path: tuple[str, ...]) -> TreeNode | None:
        """The node at ``path``, or the deepest one shown on the way to it."""
        node = self.outline_tree.root
        for key in path:
            if node is not self.outline_tree.root and not node.is_expanded:
                break
            child = next((c for c in node.children if c.data is not None and c.data.key == key), None)
            if child is None:
                break
            node = child
        return None if node is self.outline_tree.root else node

    def follow_cursor(self, row: int) -> None:
        """The bar on the innermost symbol shown that holds the editor's ``row``."""
        chain = innermost(self.symbols, row)
        if not chain:
            return
        found = self._find(tuple(s.key for s in chain))
        if found is not None and found is not self.outline_tree.cursor_node:
            self.outline_tree.move_cursor(found, animate=False)

    def on_tree_node_collapsed(self, event: Tree.NodeCollapsed) -> None:
        self.folded.add(_path(event.node))

    def on_tree_node_expanded(self, event: Tree.NodeExpanded) -> None:
        self.folded.discard(_path(event.node))

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        event.stop()
        symbol = event.node.data
        if self.source is not None and symbol is not None:
            self.app.go_to_symbol(self.source, symbol)  # type: ignore[attr-defined]
