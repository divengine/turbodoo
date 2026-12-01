# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/windows.py (ProjectTree: FileEntry, MemberEntry, the Request and
# Drop messages, the file-operation keys, the clipboard, drag and drop, the local menu by mouse, reveal,
# reload_node, the file marks, set_git and _git_mark; ProjectWindow), ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Python files unfold into the symbols of turbodoo.core.pysymbols (Odoo models, fields, methods)
# instead of Divide's outlines; no folder watching (Ctrl+R refreshes); Turbodoo's hidden names.
"""Explorer: the folder the user opened, as a tree; a Python file unfolds into its symbols.

- Enter (or a double click) on a file opens it; on a folder, opens or closes it.
- Right (or Space, or a click on ►) unfolds a folder or a Python file; Left folds it, or goes up.
- Enter on a class, a method or a field opens its file at that line.
- Typing filters the tree (Backspace, Esc); Ins new file, F7 new folder, F2 rename, Del delete,
  Ctrl+X / Ctrl+C / Ctrl+V cut, copy, paste, Ctrl+R refresh, Alt+F10 or a right click: the local menu.
  A file or folder dragged onto a folder moves there (after asking).

A file's symbols come from its open editor when it has one (unsaved changes included), else from disk.
An Odoo addon's folder (one with ``__manifest__.py``) is marked ``♦`` with its version; with the bar on it,
the status line sums up its manifest (``turbodoo.services.addons``: read as data, never run).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.await_complete import AwaitComplete
from textual.binding import Binding
from textual.message import Message
from textual.widgets import DirectoryTree
from textual.widgets._directory_tree import DirEntry
from textual.widgets._tree import TOGGLE_STYLE
from textual_vision.constants import Command, OptionFlag, WindowFlag
from textual_vision.events import CommandMessage
from textual_vision.group import TVViewMixin
from turboframe.ui.filter import Filtered, FilteredTree
from turboframe.ui.windows import _TVWindow

from turbodoo.core.addons import MANIFEST, Addon, parse_manifest
from turbodoo.core.pysymbols import ICONS, Symbol
from turbodoo.core.pysymbols import outline as python_outline
from turbodoo.core.websymbols import ICONS as WEB_ICONS
from turbodoo.i18n import _
from turbodoo.services.addons import read_addon, read_manifest
from turbodoo.services.files import FileProblem, read_source
from turbodoo.tui import icons as icons_mod
from turbodoo.tui import themes

HIDDEN_NAMES = {".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache",
                ".mypy_cache", ".ruff_cache", ".idea", ".tox", ".eggs"}
HIDDEN_SUFFIXES = (".pyc", ".pyo", ".swp", ".egg-info")
KIND_SLOTS = {"model": "lightcyan", "transient": "lightcyan", "abstract": "lightcyan", "class": "lightcyan",
              "method": "yellow", "function": "yellow", "field": "lightgreen", "attribute": "lightmagenta",
              # XML, JavaScript and stylesheets (turbodoo.core.websymbols)
              "record": "lightcyan", "view": "lightcyan", "action": "yellow", "menu": "lightgreen",
              "template": "lightcyan", "component": "lightcyan", "registry": "lightmagenta", "patch": "lightcyan",
              "selector": "lightcyan", "variable": "lightgreen", "mixin": "yellow", "at-rule": "lightmagenta"}
ICONS = {**ICONS, **WEB_ICONS}
TREE_HINT = _("Ins new file · F7 folder · F2 rename · Del delete · Alt+F10 menu")


def shown_in_explorer(path: Path) -> bool:
    return path.name not in HIDDEN_NAMES and not path.name.endswith(HIDDEN_SUFFIXES)


def symbol_text(symbol: Symbol) -> Text:
    """``M SaleOrder [sale.order]``: the kind's letter in its colour, then the label."""
    letter = ICONS.get(symbol.kind, "-")
    colour = themes.current().hex(KIND_SLOTS.get(symbol.kind, "lightgray"))
    return Text.assemble((letter, Style(color=colour, bold=True)), " ", symbol.label)


@dataclass
class FileEntry(DirEntry):
    """A Python file the Explorer can unfold into its symbols."""


@dataclass
class MemberEntry(DirEntry):
    """A symbol of a file: ``path`` is the file."""

    symbol: Symbol | None = None


class ExplorerTree(FilteredTree, DirectoryTree, TVViewMixin):
    ICON_NODE = "► "  # Turbo Vision's own glyphs (CP437), single width
    ICON_NODE_EXPANDED = "▼ "
    ICON_FILE = "  "
    BINDINGS = [
        Binding("insert", "request('new_file')", "New file", show=False),
        Binding("f7", "request('new_folder')", "New folder", show=False),
        Binding("f2", "request('rename')", "Rename", show=False),
        Binding("delete", "request('delete')", "Delete", show=False),
        Binding("ctrl+r", "request('refresh')", "Refresh", show=False),
        Binding("ctrl+x", "request('cut')", "Cut", show=False),
        Binding("ctrl+c", "request('copy')", "Copy", show=False),
        Binding("ctrl+v", "request('paste')", "Paste", show=False),
        Binding("alt+f10,shift+f10", "request('menu')", "Local menu", show=False),
        Binding("right", "unfold", "Unfold", show=False),
        Binding("left", "fold", "Fold", show=False),
        Binding("space", "toggle_node", "Fold or unfold", show=False),
    ]
    DEFAULT_CSS = """
    ExplorerTree {
        background: $window-content-background;
        color: $foreground;
        scrollbar-size: 1 1;
        scrollbar-background: $secondary;
        scrollbar-color: $background;
        scrollbar-corner-color: $secondary;
        padding: 0;
    }
    ExplorerTree > .directory-tree--folder { color: $warning; text-style: none; }
    ExplorerTree > .directory-tree--extension { text-style: none; }
    ExplorerTree > .directory-tree--hidden { color: $secondary; }
    ExplorerTree > .tree--guides, ExplorerTree > .tree--guides-hover, ExplorerTree > .tree--guides-selected {
        color: $secondary;
    }
    ExplorerTree > .tree--cursor, ExplorerTree:focus > .tree--cursor {
        color: $text; background: $secondary; text-style: none;
    }
    ExplorerTree > .tree--highlight, ExplorerTree > .tree--highlight-line { background: $window-content-background; }
    """

    class Request(Message):
        """The user asked for a file operation (handled by the app)."""

        def __init__(self, tree: "ExplorerTree", action: str, screen_at: tuple[int, int] | None = None) -> None:
            super().__init__()
            self.tree, self.action, self.screen_at = tree, action, screen_at

    class Drop(Message):
        """A file or a folder dragged onto a folder (the app asks, then moves it)."""

        def __init__(self, tree: "ExplorerTree", source: Path, folder: Path) -> None:
            super().__init__()
            self.tree, self.source, self.folder = tree, source, folder

    class MemberSelected(Message):
        """Enter on a symbol: open its file there."""

        def __init__(self, tree: "ExplorerTree", path: Path, symbol: Symbol) -> None:
            super().__init__()
            self.tree, self.path, self.symbol = tree, path, symbol

    def __init__(self, path: Path, icons: str = icons_mod.PLAIN) -> None:
        super().__init__(path)
        self.tv_options = OptionFlag.SELECTABLE
        self.icons = icons
        self.auto_expand = False  # Enter opens a file; a folder toggles in _on_tree_node_selected
        self.guide_depth = 2  # a narrow window: names before guides
        self.clipboard: tuple[Path, bool] | None = None  # (path, cut): what Ctrl+V pastes
        self._press = None  # (node, y) of a button-1 press: a drag once the mouse moves a row
        self._drag = None  # the node dragged
        self._drop = None  # the folder node it would go into
        self._swallow_click = False  # the click that ends a drag opens nothing
        self._reveals = 0
        # git (turbodoo.tui.git): a changed file's letter, the folders holding changes, what git ignores
        self.git_files: dict[Path, str] = {}
        self.git_folders: set[Path] = set()
        self.git_ignored: set[Path] = set()
        # Odoo addons: a folder's mark (None: not an addon; "": an addon without a version), its summary
        self._addon_marks: dict[Path, str | None] = {}
        self._addons: dict[Path, Addon | None] = {}

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self._repaint())

    def _repaint(self) -> None:
        self._invalidate()
        self.refresh()

    def filter_paths(self, paths):
        return [p for p in paths if shown_in_explorer(p)]

    def filter_text_of(self, node) -> str:
        data = node.data
        if isinstance(data, MemberEntry) and data.symbol is not None:
            return data.symbol.label
        return data.path.name if data is not None else str(node.label)

    # ------------------------------------------------------------ labels
    def render_label(self, node, base_style, style):
        text = self._label(node, base_style, style)
        data = node.data
        if data is not None and not isinstance(data, MemberEntry):
            if self.clipboard is not None and self.clipboard[1] and data.path == self.clipboard[0]:
                text.stylize(Style(dim=True))  # cut: it goes where Ctrl+V says
            if node is self._drop:
                text.stylize(Style(reverse=True))  # where a drag would drop it
            if self.git_files or self.git_folders or self.git_ignored:
                self._git_mark(text, node, data.path, style)
            if type(data) is DirEntry and node.allow_expand:
                mark = self.addon_mark(data.path)
                if mark is not None:
                    bar = style if self.cursor_node is node else Style()
                    colour = themes.current().hex(KIND_SLOTS["model"])
                    text.append(" ♦", Style(color=colour, bold=True) + bar)
                    if mark:
                        text.append(f" {mark}", Style(dim=True) + bar)
        return text

    # ------------------------------------------------------------ Odoo addons
    def addon_mark(self, folder: Path) -> str | None:
        """The version of the addon at ``folder`` ("" without one, "?" with an unreadable manifest), or None
        when it is not an addon. Only the manifest is read, once (Ctrl+R reads again)."""
        if folder not in self._addon_marks:
            mark = None
            manifest = folder / MANIFEST
            try:
                found = manifest.is_file()
            except OSError:
                found = False
            if found:
                text, _why = read_manifest(manifest)
                parsed = parse_manifest(text)[0] if text is not None else None
                mark = (parsed.version or "") if parsed is not None else "?"
            self._addon_marks[folder] = mark
        return self._addon_marks[folder]

    def addon_at(self, folder: Path) -> Addon | None:
        """The addon at ``folder`` (its manifest and files), or None."""
        if folder not in self._addons:
            self._addons[folder] = read_addon(folder) if self.addon_mark(folder) is not None else None
        return self._addons[folder]

    def forget_addons(self) -> None:
        self._addon_marks.clear()
        self._addons.clear()

    def hint(self) -> str:
        """The status line's text: the addon under the bar summed up, else the keys."""
        node = self.cursor_node
        data = node.data if node is not None else None
        if type(data) is DirEntry and node.allow_expand:
            addon = self.addon_at(data.path)
            if addon is not None:
                return addon.summary()
        return TREE_HINT

    def watch_cursor_line(self, previous_line: int, line: int) -> None:
        super().watch_cursor_line(previous_line, line)
        if self.is_attached and hasattr(self.app, "update_status"):
            self.app.update_status()  # type: ignore[attr-defined]

    def set_git(self, files: dict[Path, str], folders: set[Path], ignored: set[Path]) -> None:
        """What git says of the files (``turbodoo.services.git.marks``): drawn beside their names."""
        if (files, folders, ignored) != (self.git_files, self.git_folders, self.git_ignored):
            self.git_files, self.git_folders, self.git_ignored = files, folders, ignored
            self._repaint()

    def _git_mark(self, text: Text, node, path: Path, style: Style) -> None:
        """M, A, ?... after a changed file's name, • after a folder that holds changes; what git ignores, dimmed."""
        from turbodoo.tui.git import CODES

        bar = style if self.cursor_node is node else Style()
        palette = themes.current()
        code = self.git_files.get(path)
        if code is not None:
            text.append(f" {code}", Style(color=palette.hex(CODES.get(code, "white")), bold=True) + bar)
        elif path in self.git_folders:
            text.append(" •", Style(color=palette.hex(CODES["M"]), bold=True) + bar)
        elif path in self.git_ignored or any(p in self.git_ignored for p in path.parents):
            text.stylize(Style(dim=True))

    def _label(self, node, base_style, style):
        data = node.data
        if isinstance(data, MemberEntry) and data.symbol is not None:
            prefix = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE) if node._allow_expand else "  "
            label = symbol_text(data.symbol)
            if self.cursor_node is node:
                label.stylize(style)  # the bar: one colour from end to end
            return Text.assemble((prefix, base_style), label)
        if isinstance(data, FileEntry):
            # a file that unfolds: drawn as a file, its ► / ▼ where files have their mark
            node._allow_expand = False
            try:
                text = super().render_label(node, base_style, style)
            finally:
                node._allow_expand = True
            if not self.is_mounted:
                return text
            arrow = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE)[0]
            colour = None
            if self.icons == icons_mod.MARKS:  # folded, its mark (a click on it unfolds); unfolded, ▼ in its colour
                mark, colour = icons_mod.mark_for(data.path)
                arrow = arrow if node.is_expanded else mark
            return Text.assemble((arrow, base_style + TOGGLE_STYLE + Style(color=colour) + style), text[1:])
        text = super().render_label(node, base_style, style)
        if self.icons != icons_mod.MARKS or data is None or node._allow_expand or not self.is_mounted:
            return text
        # the file's mark in the blank cell where a folder has its ►: the same width
        mark, colour = icons_mod.mark_for(data.path)
        return Text.assemble((mark, base_style + Style(color=colour) + style), text[1:])

    def set_icons(self, mode: str) -> None:
        if mode != self.icons:
            self.icons = mode
            self._repaint()

    def set_clipboard(self, path: Path | None, cut: bool = False) -> None:
        """What Ctrl+V pastes (None: nothing); a cut one is drawn dim."""
        self.clipboard = (path, cut) if path is not None else None
        self._repaint()

    # ------------------------------------------------------------ members
    def _populate_node(self, node, content) -> None:
        if isinstance(node.data, FileEntry):  # reloaded while unfolded: its symbols again
            self.fill_members(node)
            return
        if isinstance(node.data, MemberEntry):
            node.expand()
            return
        selected = self.selected_path  # the bar on one of its entries stays on it
        here = node.data.path if node.data is not None else Path(self.path)
        keep = selected is not None and selected.parent == here
        node.remove_children()
        again = None
        for path in content:
            folder = self._safe_is_dir(path)
            unfolds = not folder and path.suffix == ".py"
            child = node.add(path.name, data=FileEntry(path) if unfolds else DirEntry(path),
                             allow_expand=folder or unfolds)
            if keep and path == selected:
                again = child
        node.expand()
        if again is not None:
            self._clear_line_cache()
            _lines = self._tree_lines
            if again._line >= 0:
                self.move_cursor(again, animate=False)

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

    @property
    def member(self) -> Symbol | None:
        """The symbol under the bar, if the bar is on one."""
        node = self.cursor_node
        return node.data.symbol if node is not None and isinstance(node.data, MemberEntry) else None

    # ------------------------------------------------------------ requests and the mouse
    def action_request(self, action: str) -> None:
        self.post_message(self.Request(self, action, self.cursor_screen_at() if action == "menu" else None))

    def on_key(self, event: events.Key) -> None:
        # before the filter's own: Esc there empties the filter first
        if event.key == "escape" and not self.filter_text:
            if self._drag is not None:
                self._end_drag()
            elif self.clipboard is not None and self.clipboard[1]:
                self.set_clipboard(None)
            else:
                return
            event.stop()
            event.prevent_default()
            return
        self.filter_key(event)

    def on_paste(self, event: events.Paste) -> None:
        # Ctrl+V is taken by some terminals themselves, which send what their clipboard holds as a paste
        if self.clipboard is not None:
            event.stop()
            event.prevent_default()
            self.action_request("paste")

    def on_mouse_down(self, event: events.MouseDown) -> None:
        self._swallow_click = False
        self._press = None
        if event.button == 3:
            event.stop()
            line = event.y + self.scroll_offset.y
            if 0 <= line < self.last_line + 1:
                self.cursor_line = line
            self.post_message(self.Request(self, "menu", (event.screen_x, event.screen_y)))
        elif event.button == 1:
            node = self._node_under(event.x, event.y)
            if node is not None and node is not self.root and node.data is not None \
                    and not isinstance(node.data, MemberEntry):
                self._press = (node, event.y)

    def _node_under(self, x: float, y: float):
        if not (0 <= x < self.size.width and 0 <= y < self.size.height):
            return None
        line = int(y) + self.scroll_offset.y
        return self.get_node_at_line(line) if 0 <= line <= self.last_line else None

    def _folder_node(self, node):
        """The folder node a drop on ``node`` goes into (a file's: its folder)."""
        while node is not None and not (node is self.root or (node.allow_expand and type(node.data) is DirEntry)):
            node = node.parent
        return node

    def drop_target(self, x: float, y: float):
        """The folder node a drag let go at (x, y) would go into, or None (outside, where it already is,
        or inside the folder dragged)."""
        if self._drag is None or not (0 <= x < self.size.width and 0 <= y < self.size.height):
            return None
        node = self._node_under(x, y)
        folder = self._folder_node(node) if node is not None else self.root  # below the last row: the folder
        if folder is None or folder.data is None:
            return None
        source, into = self._drag.data.path, folder.data.path
        if into == source.parent or into == source or source in into.parents:
            return None
        return folder

    def _set_drop(self, node) -> None:
        if node is not self._drop:
            self._drop = node
            self._repaint()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._press is None:
            return
        if event.button != 1:  # let go somewhere we did not hear of
            self._end_drag()
            self._press = None
            return
        node, y0 = self._press
        if self._drag is None:
            if int(event.y) == int(y0):
                return
            self._drag = node
            self.capture_mouse()
        if event.y < 1:  # at the edges, the tree scrolls
            self.scroll_relative(y=-1, animate=False, immediate=True)
        elif event.y >= self.size.height - 1:
            self.scroll_relative(y=1, animate=False, immediate=True)
        self._set_drop(self.drop_target(event.x, event.y))

    def on_mouse_up(self, event: events.MouseUp) -> None:
        drag, folder = self._drag, self._drop
        self._press = None
        if drag is None:
            return
        self._end_drag()
        self._swallow_click = True
        event.stop()
        if folder is not None:
            self.post_message(self.Drop(self, drag.data.path, folder.data.path))

    def _end_drag(self) -> None:
        if self._drag is not None:
            self._drag = None
            self.release_mouse()
        self._set_drop(None)

    async def _on_click(self, event: events.Click) -> None:
        if self._swallow_click:  # the end of a drag
            self._swallow_click = False
            event.stop()
            event.prevent_default()
            return
        if event.button == 3:  # the right button opens the local menu (on mouse down), not the file
            event.stop()
            event.prevent_default()
            return
        # a click puts the bar on a file or a symbol, a double click opens it (a folder opens with one)
        meta = event.style.meta
        if event.button == 1 and event.chain < 2 and "line" in meta and not meta.get("toggle", False):
            node = self.get_node_at_line(meta["line"])
            if node is not None and (not node.allow_expand or isinstance(node.data, (FileEntry, MemberEntry))):
                event.prevent_default()
                self.cursor_line = meta["line"]

    def cursor_screen_at(self) -> tuple[int, int]:
        region = self.content_region
        y = region.y + max(0, self.cursor_line - self.scroll_offset.y)
        return region.x + 2, min(y, region.bottom - 1)

    # ------------------------------------------------------------ where things are
    @property
    def selected_path(self) -> Path | None:
        node = self.cursor_node
        return node.data.path if node is not None and node.data is not None and node is not self.root else None

    @property
    def target_folder(self) -> Path:
        """Where new files go: the folder under the cursor, or the folder of the file under it."""
        path = self.selected_path
        if path is None:
            return Path(self.path)
        return path if path.is_dir() else path.parent

    def _node_for(self, path: Path):
        stack = [self.root]
        while stack:
            node = stack.pop()
            if node.data is not None and node.data.path == path and not isinstance(node.data, MemberEntry):
                return node
            stack.extend(node.children)
        return None

    def reload_node(self, node) -> AwaitComplete:
        """Textual's, unless the tree has gone (its window closed, Turbodoo quitting) before or while it reloads."""
        return AwaitComplete(self._reload_if_here(node))

    async def _reload_if_here(self, node) -> None:
        if not self.is_attached:
            return
        self.forget_addons()  # a manifest may have changed
        try:
            await self._reload(node)
        except Exception:
            if self.is_attached:  # not the tree going: a real error
                raise

    async def reveal(self, path: Path) -> None:
        """Reload the folders on the way to ``path`` and put the cursor on it (for a few seconds at most:
        the tree's loader may fill a folder again after the bar was put in it)."""
        loop = asyncio.get_running_loop()
        give_up = loop.time() + 3.0
        attempt = 0
        target = path.resolve()
        self._reveals = turn = self._reveals + 1  # a later reveal takes over from this one
        while True:
            if self._reveals != turn or not self.is_attached:
                return
            found = await self._reveal_once(path, reload=attempt == 0)
            while not self._load_queue.empty() and loop.time() < give_up:
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.05)  # (the loader's last folder, after the queue emptied)
            if not self.is_attached or self._reveals != turn:
                return
            if found and (self.selected_path == target or not self._can_show(target)):
                return
            if loop.time() >= give_up:
                return
            attempt += 1
            await asyncio.sleep(min(0.05 * attempt, 0.25))

    def _can_show(self, path: Path) -> bool:
        return path.exists() and Path(self.path).resolve() in path.parents

    async def _reveal_once(self, path: Path, reload: bool = True) -> bool:
        root = Path(self.path).resolve()
        path = path.resolve()
        try:
            parts = path.relative_to(root).parts
        except ValueError:
            return True
        node = self.root
        if reload:
            await self.reload_node(node)
            if not self.is_attached:
                return True
        current = root
        for part in parts:
            current = current / part
            child = next((c for c in node.children if c.data is not None and c.data.path == current
                          and not isinstance(c.data, MemberEntry)), None)
            if child is None:
                if not current.exists():
                    return True  # not there (any more): nothing to show
                if not reload:
                    await self.reload_node(node)
                return False
            node = child
            if current != path and node.allow_expand:
                if reload:
                    await self.reload_node(node)
                    if not self.is_attached:
                        return True
                elif not node.is_expanded:
                    node.expand()
                    return False
        self._clear_line_cache()  # lines are rebuilt lazily: node.line may be stale or -1 until then
        _lines = self._tree_lines
        if node._line < 0 and node is not self.root:
            return False
        self.move_cursor(node, animate=False)
        return True


class ExplorerWindow(_TVWindow):
    """Window > Explorer: the open folder (Ctrl+B)."""

    WIDTH = 32

    def __init__(self, root: Path, icons: str = icons_mod.PLAIN, number: int = 0) -> None:
        self.root = root
        self.explorer_tree = ExplorerTree(root, icons=icons)
        super().__init__(root.name or str(root), number=number,
                         flags=WindowFlag.MOVE | WindowFlag.CLOSE | WindowFlag.ZOOM | WindowFlag.GROW)
        self.tv_options &= ~OptionFlag.TILEABLE  # Window > Tile arranges the editors beside it

    def compose_content(self) -> ComposeResult:
        yield Filtered(self.explorer_tree)

    def on_command_message(self, message: CommandMessage) -> None:
        if message.command == Command.CLOSE:
            message.stop()
            message.prevent_default()
            self.app.request_close(self)  # type: ignore[attr-defined]
