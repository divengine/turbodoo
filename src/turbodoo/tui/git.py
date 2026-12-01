# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/git.py, ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Turbodoo's windows, Explorer, editors, dialogs and layout; left out: Blame, Branches, pull, push,
# fetch, discard, amend, merge, stash and new branches (no destructive or remote operation in this slice);
# the commit dialog without "amend"; the panes painted from the theme's editor colours; Changes redraws its
# diff pane after each reload.
"""The Git menu: what changed, the history, and git run for them.

``GitMixin`` is part of the app. A folder inside a git repository gets:

- **Git > Changes**: the files that changed, in their areas (conflicts, staged,
  changes, untracked), the diff of the focused one beside them. Space stages or
  unstages it (on an area: all of it), Enter opens it, Ctrl+K commits;
- **Git > History**: the commits with the graph of their branches; under the
  list, the focused commit (its message, who, when, the files); Enter shows its
  diff. **File history**: only the commits of the file being edited;
- **Commit**: a message and what goes in; git's output in the "Git" window;
  **Diff of the file**: the file being edited against the last commit.

The Explorer marks changed files (``M``, ``A``, ``?``...) and the folders that
hold them, and says on its bottom border the branch and how far it is from its
upstream (``main ↑1 ↓2``) and how many files changed; editors mark changed lines
in their gutter. The state is read again every few seconds, after a save and
after every Git action, in the background.

Nothing here discards changes, amends or rewrites commits, switches, merges or
deletes branches, stashes, or talks to a remote: those need their own reviewed
confirmation flows.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.color import Color
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Static, Tree
from textual_vision.button import Button
from textual_vision.cluster import CheckBoxes
from textual_vision.constants import Command, OptionFlag
from textual_vision.group import TVViewMixin
from textual_vision.label import Label
from turboframe.ui.diffview import DiffView, highlight_spans
from turboframe.ui.filter import Filtered, FilteredTree
from turboframe.ui.windows import HRule, IndicatorFrame, VRule, _TVWindow

from turbodoo.i18n import _, ngettext
from turbodoo.services import git, preferences
from turbodoo.tui import themes
from turbodoo.tui.dialogs import _Dialog, information
from turbodoo.tui.editor import CodeEditor


def editor_colours(path: str, text: str) -> list[list[tuple[int, int, str]]]:
    """The colours Turbodoo's editor gives ``text`` as a file at ``path`` (per line, (start, end, token kind)):
    the diff viewer paints the code with them; none for a file the editor has no language for."""
    editor = CodeEditor(text, path=Path(path), read_only=True)
    return highlight_spans(editor, text) if editor.language else []


# TurboFrame's diff viewer (Git's windows, the RAD previews): the side-by-side choice is kept in the user's
# preferences, the code painted in the editor's colours
DiffView.store = preferences
DiffView.syntax = editor_colours

LOG_LINES = 2000
REFRESH = 5.0  # seconds between two looks at the repository (the Explorer's border and marks)

CM_GIT_CHANGES = Command.USER + 160
CM_GIT_HISTORY = Command.USER + 161
CM_GIT_COMMIT = Command.USER + 163
CM_GIT_DIFF_FILE = Command.USER + 167
CM_GIT_FILE_HISTORY = Command.USER + 168
# the windows' local menus (Alt+F10)
CM_GIT_STAGE = Command.USER + 170
CM_GIT_STAGE_ALL = Command.USER + 171
CM_GIT_UNSTAGE_ALL = Command.USER + 172
CM_GIT_OPEN = Command.USER + 174
CM_GIT_DIFF = Command.USER + 179
CM_GIT_COPY = Command.USER + 180
GIT_COMMANDS = {CM_GIT_CHANGES, CM_GIT_HISTORY, CM_GIT_COMMIT, CM_GIT_DIFF_FILE, CM_GIT_FILE_HISTORY}

# Colour slots (every palette gives each a colour that reads on its windows).
AREA, PATH = "lightcyan", "white"
CODES = {"M": "yellow", "A": "lightgreen", "D": "lightred", "R": "lightcyan", "C": "lightcyan", "T": "yellow",
         "U": "lightmagenta", "?": "lightgray"}
GRAPH = ("lightcyan", "lightmagenta", "lightgreen", "yellow", "lightred", "lightblue")
HASH, WHEN, WHO, HEAD, LOCAL, REMOTE, TAG = (
    "yellow", "lightgray", "cyan", "lightcyan", "lightgreen", "lightred", "yellow")

AREAS = ("conflicts", "staged", "changes", "untracked")


def area_title(area: str) -> str:
    return {"conflicts": _("Conflicts"), "staged": _("Staged (the next commit)"), "changes": _("Changes"),
            "untracked": _("Untracked")}[area]


def when(seconds: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds)) if seconds else ""


def where(status: git.Status) -> str:
    """``main ↑1 ↓2``: the branch, then how far it is from its upstream."""
    name = status.branch or _("detached at {oid}").format(oid=status.oid[:7] or "?")
    if status.ahead:
        name += f" ↑{status.ahead}"
    if status.behind:
        name += f" ↓{status.behind}"
    return name


# ------------------------------------------------------------------ the diff
class DiffWindow(_TVWindow):
    """A file's or a commit's diff."""

    HINT = _('Enter open the file there · N/P next/previous change · S side by side or unified · Alt+F3 close')

    def __init__(self, title: str, text: str, number: int = 0) -> None:
        super().__init__(title, number=number)
        self.view = DiffView()
        self.text = text

    def compose_content(self) -> ComposeResult:
        yield self.view

    def on_mount(self) -> None:
        super().on_mount()
        self.view.show(self.text)
        self.call_after_refresh(self.view.focus)


class GitLogWindow(_TVWindow):
    """What git said (read only; white on black, like Output)."""

    DEFAULT_CSS = """
    GitLogWindow { background: $turbodoo-output-bg; }
    GitLogWindow IndicatorFrame .frame--active { color: $turbodoo-output-frame; }
    GitLogWindow IndicatorFrame .frame--passive { color: $turbodoo-output-frame-passive; }
    GitLogWindow IndicatorFrame .frame--title { color: $turbodoo-output-frame; }
    """

    def __init__(self, number: int = 0) -> None:
        super().__init__(_('Git'), number=number)
        self.view = CodeEditor("", path=Path("git.log"), read_only=True)
        self.lines: list[str] = []

    def compose_content(self) -> ComposeResult:
        yield self.view

    def add(self, line: str) -> None:
        self.lines.append(line)
        del self.lines[:-LOG_LINES]
        self.call_after_refresh(self._show)

    def _show(self) -> None:
        text = "\n".join(self.lines)
        if text != self.view.text:
            self.view.load_text(text)
            last = len(self.lines) - 1
            self.view.move_cursor((max(0, last), len(self.lines[last]) if self.lines else 0))


# ------------------------------------------------------------------ trees
@dataclass(frozen=True)
class Row:
    """A row of a Git window: a group (an area, Local, a remote) or an item (a change, a commit, a branch)."""

    kind: str  # "group" | "change" | "commit" | "branch" | "none"
    key: str
    item: object = None


class GitTree(FilteredTree, Tree[Row], TVViewMixin):
    """The trees of the Git windows: the editor's colours, folds with the arrows."""

    ICON_NODE = "► "  # Turbo Vision's own (CP437), like the outline's
    ICON_NODE_EXPANDED = "▼ "
    BINDINGS = [
        Binding("right", "unfold", "Unfold", show=False),
        Binding("left", "fold", "Fold", show=False),
        Binding("space", "space", "Space", show=False),  # Git > Changes: stage (Tree's own folds)
    ]
    DEFAULT_CSS = """
    GitTree {
        width: 1fr; height: 1fr;
        background: $turbodoo-editor-bg;
        color: $turbodoo-editor-text;
        scrollbar-size: 0 0;
        padding: 0;
    }
    GitTree > .tree--guides, GitTree > .tree--guides-hover, GitTree > .tree--guides-selected {
        color: $turbodoo-editor-gutter;
    }
    GitTree > .tree--cursor, GitTree:focus > .tree--cursor {
        color: $turbodoo-editor-selection; background: $turbodoo-editor-selection-bg; text-style: none;
    }
    GitTree > .tree--highlight, GitTree > .tree--highlight-line { background: $turbodoo-editor-bg; }
    """

    def __init__(self, window, name: str) -> None:
        super().__init__(name)
        self._window = window
        self.show_root = False
        self.auto_expand = False  # Enter opens; the arrows fold
        self.guide_depth = 2
        self.tv_options = OptionFlag.SELECTABLE

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.repaint())

    def repaint(self) -> None:
        self._invalidate()
        self.refresh()

    def filter_text_of(self, node) -> str:
        return self._window.filter_text_of(node)

    def render_label(self, node, base_style, style):
        row: Row | None = node.data
        if row is None or row.kind in ("group", "none"):
            label = Text(str(node.label), Style(color=themes.current().hex(AREA), bold=row is not None and row.kind == "group"))
        else:
            label = self._window.label_of(row)
        if self.cursor_node is node:
            label.stylize(style)  # the bar: one colour from end to end
        if node.allow_expand:
            prefix = (self.ICON_NODE_EXPANDED if node.is_expanded else self.ICON_NODE, base_style)
        else:
            prefix = ("  " if row is None or row.kind != "commit" else "", base_style)
        return Text.assemble(prefix, label)

    def action_space(self) -> None:
        stage = getattr(self._window, "action_stage", None)
        if stage is not None:
            stage()
        elif self.cursor_node is not None and self.cursor_node.allow_expand:
            self.cursor_node.toggle()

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

    async def _on_click(self, event: events.Click) -> None:
        # a click puts the bar on a row, a double click opens it; ► ▼ fold
        meta = event.style.meta
        if event.button == 1 and "line" in meta and not meta.get("toggle", False):
            event.prevent_default()
            self.cursor_line = meta["line"]
            if event.chain >= 2:
                self.action_select_cursor()

    def find(self, key: str):
        stack = list(self.root.children)
        while stack:
            node = stack.pop(0)
            if node.data is not None and node.data.key == key:
                return node
            stack.extend(node.children)
        return None

    def put_bar(self, key: str | None) -> bool:
        node = self.find(key) if key else None
        if node is None:
            return False
        self.call_after_refresh(lambda: self.move_cursor(node, animate=False))
        return True

    def first_item(self):
        stack = list(self.root.children)
        while stack:
            node = stack.pop(0)
            if node.data is not None and node.data.kind not in ("group", "none"):
                return node
            stack.extend(node.children)
        return None


class _GitWindow(_TVWindow):
    """A Git window: a tree at the left over the repository's state, a view at the right."""

    HINT = ""
    REMOTE = False  # it asks a server (the forge): not reloaded after every local change
    LEFT = 44
    BINDINGS = [
        Binding("ctrl+r", "reload", show=False),
        Binding("alt+f10,shift+f10", "local_menu", show=False),
    ]

    def __init__(self, title: str, root: Path, number: int = 0) -> None:
        self.repo = root
        super().__init__(title, number=number)
        self.git_tree = GitTree(self, "git")
        self.state = Static("", classes="git-state", markup=False)
        self.status = git.Status()
        self.last: str | None = None  # the last command and how it ended
        self._folded: set[str] = set()

    DEFAULT_CSS = """
    _GitWindow .git-left { height: 1fr; }
    _GitWindow .git-state { height: 3; padding: 0 1; }
    _GitWindow .git-right { height: 1fr; width: 1fr; }
    _GitWindow .git-info { padding: 0 1; }
    """

    def compose_left(self) -> ComposeResult:
        with Vertical(classes="git-left") as left:
            left.styles.width = self.LEFT
            yield Filtered(self.git_tree)
            yield HRule()
            yield self.state

    def on_mount(self) -> None:
        super().on_mount()
        self.call_after_refresh(self.paint)
        self.call_after_refresh(self.reload)
        self.call_after_refresh(self.git_tree.focus)
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.call_after_refresh(self.paint))

    def paint(self) -> None:
        """The editor's colours on the panes (the state, the commit's details): they follow the theme."""
        normal = themes.current().style("editor-text", "editor-bg")
        bg = Color.from_rich_color(normal.bgcolor) if normal.bgcolor else None
        fg = Color.from_rich_color(normal.color) if normal.color else None
        for box in (self.state, *self.query(".git-left, .git-right, .git-info")):
            box.styles.background = bg
            box.styles.color = fg
        self.git_tree.repaint()

    def label_of(self, row: Row) -> Text:
        return Text(row.key)

    def filter_text_of(self, node) -> str:
        return str(node.label)

    def show_state(self, *lines: str) -> None:
        text = [where(self.status) + (f" · {self.status.upstream}" if self.status.upstream else _(" · no upstream")), *lines]
        if self.last:
            text.append(self.last)
        self.state.update("\n".join(text[:3]))

    def remember_folds(self) -> None:
        stack = list(self.git_tree.root.children)
        while stack:
            node = stack.pop()
            if node.data is not None and node.allow_expand:
                (self._folded.discard if node.is_expanded else self._folded.add)(node.data.key)
            stack.extend(node.children)

    def on_tree_node_collapsed(self, event: Tree.NodeCollapsed) -> None:
        event.stop()
        if event.node.data is not None:
            self._folded.add(event.node.data.key)

    def on_tree_node_expanded(self, event: Tree.NodeExpanded) -> None:
        event.stop()
        if event.node.data is not None:
            self._folded.discard(event.node.data.key)

    def on_tree_node_highlighted(self, event: Tree.NodeHighlighted) -> None:
        event.stop()
        self.focused_row(event.node.data)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        event.stop()
        row = event.node.data
        if row is None or row.kind == "none":
            return
        if row.kind == "group":
            event.node.toggle()
        else:
            self.chosen(row)

    def focused_row(self, row: Row | None) -> None:
        pass

    def chosen(self, row: Row) -> None:
        pass

    @property
    def row(self) -> Row | None:
        node = self.git_tree.cursor_node
        return node.data if node is not None else None

    def action_reload(self) -> None:
        self.reload()

    def reload(self) -> None:
        pass

    def action_local_menu(self) -> None:
        self.app.git_action(self, "menu")  # type: ignore[attr-defined]


# ------------------------------------------------------------------ changes
class GitChangesWindow(_GitWindow):
    """The files that changed, in their areas | the focused one's diff."""

    HINT = _('Space stage/unstage · Enter open · Ctrl+K commit · Tab the diff · Ctrl+R reload · Alt+F10 more')
    BINDINGS = [
        Binding("space", "stage", show=False),
        Binding("ctrl+k", "commit", show=False),
    ]

    def __init__(self, root: Path, number: int = 0) -> None:
        super().__init__(_('Git: changes'), root, number=number)
        self.diff = DiffView()
        self.change: git.Change | None = None
        self.merging = False

    def compose_content(self) -> ComposeResult:
        with Horizontal():
            yield from self.compose_left()
            yield VRule()
            with Vertical(classes="git-right"):
                yield self.diff

    def label_of(self, row: Row) -> Text:
        change: git.Change = row.item  # type: ignore[assignment]
        palette = themes.current()
        path = f"{change.orig} -> {change.path}" if change.orig else change.path
        return Text.assemble((f"{change.code} ", Style(color=palette.hex(CODES.get(change.code, PATH)), bold=True)),
                             (path, Style(color=palette.hex(PATH))))

    def filter_text_of(self, node) -> str:
        row: Row | None = node.data
        return row.item.path if row is not None and row.kind == "change" else str(node.label)  # type: ignore[union-attr]

    @work(group="git-changes", exclusive=True)
    async def reload(self) -> None:
        try:
            self.status = await git.status(self.repo)
            self.merging = await git.merging(self.repo)
        except git.GitError as exc:
            self.state.update(f"[!] {exc}")
            return
        tree = self.git_tree
        keep = self.row.key if self.row is not None else None
        self.remember_folds()
        tree.clear()
        for area in AREAS:
            changes = self.status.area(area)
            if not changes:
                continue
            group = tree.root.add(f"{area_title(area)}  {len(changes)}", Row("group", area), expand=area not in self._folded)
            for change in changes:
                group.add_leaf(change.path, Row("change", f"{area}:{change.path}", change))
        if self.status.clean:
            tree.root.add_leaf(_('Nothing changed since the last commit'), Row("none", "none"))
        if not tree.put_bar(keep):
            first = tree.first_item()
            if first is not None:
                tree.put_bar(first.data.key)
            else:
                self.focused_row(None)
        # the bar may land on the line it was on: no highlight then, so the right pane follows here
        self.call_after_refresh(lambda: self.focused_row(self.row) if self.is_attached else None)
        staged = len(self.status.area("staged"))
        if self.merging:
            conflicts = len(self.status.area("conflicts"))
            self.show_state(_("Merging: solve the conflicts (Space marks one solved), then Ctrl+K") if conflicts
                            else _("Merging: no conflicts left, Ctrl+K commits the merge"))
            self.app.git_status_changed(self.status)  # type: ignore[attr-defined]
            return
        self.show_state(ngettext("{n} file staged", "{n} files staged", staged).format(n=staged) + " · "
                        + ngettext("{n} other change", "{n} other changes", len(self.status.changes) - staged).format(
                            n=len(self.status.changes) - staged))
        self.app.git_status_changed(self.status)  # type: ignore[attr-defined]

    def focused_row(self, row: Row | None) -> None:
        if row is None or row.kind != "change":
            self.change = None
            if row is not None and row.kind == "group":
                count = len(self.status.area(row.key))
                self.diff.show_message(area_title(row.key) + "\n\n" + {
                    "conflicts": _("Files git could not merge by itself: edit them, then Space marks them solved."),
                    "staged": _("What the next commit takes (Ctrl+K commits it). Space takes a file out."),
                    "changes": _("Files changed since the last commit, not staged yet: Space stages them."),
                    "untracked": _("Files git does not follow yet: Space stages them."),
                }[row.key] + "\n\n" + ngettext("{n} file", "{n} files", count).format(n=count))
            else:
                self.diff.show_message(_("Nothing changed: the working tree is the last commit.") if self.status.clean else "")
            return
        self.change = row.item  # type: ignore[assignment]
        self.show_diff(row.item)  # type: ignore[arg-type]

    @work(group="git-diff", exclusive=True)
    async def show_diff(self, change: git.Change) -> None:
        if change.area == "conflicts":  # the file with git's markers: our side, theirs
            try:
                text = (self.repo / change.path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                text = str(exc)
            if self.change is change:
                self.diff.show(text, conflict=True, path=change.path)
            return
        try:
            text = await git.diff_of(self.repo, change)
        except git.GitError as exc:
            text = str(exc)
        if self.change is change:
            if text.strip():
                self.diff.show(text)
            else:
                self.diff.show_message(_("(no differences in the text)"))

    def chosen(self, row: Row) -> None:
        self.app.git_action(self, "open")  # type: ignore[attr-defined]

    def action_stage(self) -> None:
        self.app.git_action(self, "stage")  # type: ignore[attr-defined]

    def action_commit(self) -> None:
        self.app.git_action(self, "commit")  # type: ignore[attr-defined]


# ------------------------------------------------------------------ history
class GitHistoryWindow(_GitWindow):
    """The commits, with the graph, over the focused one."""

    HINT = _('Enter its diff · Ctrl+R reload · Alt+F10 copy the hash')
    LEFT = 0  # the list takes the room; the commit is at the right

    def __init__(self, root: Path, path: str | None = None, number: int = 0) -> None:
        title = _('Git: history of {file}').format(file=path) if path else _('Git: history')
        super().__init__(title, root, number=number)
        self.path = path
        self.info = Static("", classes="git-info", markup=False)
        self.commits: list[git.Commit] = []
        self.commit: git.Commit | None = None

    DEFAULT_CSS = """
    GitHistoryWindow .git-left { width: 1fr; height: 1fr; }
    GitHistoryWindow .git-state { height: 1; }
    GitHistoryWindow .git-right { width: 1fr; height: 11; }
    """

    def compose_content(self) -> ComposeResult:
        with Vertical():
            with Vertical(classes="git-left"):
                yield Filtered(self.git_tree)
            yield HRule()
            yield self.state
            with VerticalScroll(classes="git-right"):
                yield self.info

    def show_state(self, *lines: str) -> None:
        text = " · ".join([where(self.status), *lines] + ([self.last] if self.last else []))
        self.state.update(text)

    def label_of(self, row: Row) -> Text:
        c: git.Commit = row.item  # type: ignore[assignment]
        palette = themes.current()
        out = Text()
        for i, ch in enumerate(c.graph.ljust(self.graph_width)):
            out.append(ch, Style(color=palette.hex(GRAPH[(i // 2) % len(GRAPH)]), bold=ch == "*"))
        if not c.oid:
            return out
        out.append(f" {c.short} ", Style(color=palette.hex(HASH)))
        out.append(f"{when(c.time)[:10]} ", Style(color=palette.hex(WHEN)))
        out.append(f"{c.author[:12]:<12} ", Style(color=palette.hex(WHO)))
        for ref in c.refs:
            if ref.startswith("HEAD -> "):
                out.append(f"[{ref[8:]}]", Style(color=palette.hex(HEAD), bold=True))
            elif ref == "HEAD":
                out.append("[HEAD]", Style(color=palette.hex(HEAD), bold=True))
            elif ref.startswith("tag: "):
                out.append(f"<{ref[5:]}>", Style(color=palette.hex(TAG), bold=True))
            elif "/" in ref and ref.split("/", 1)[0] in self.remotes:
                out.append(f"[{ref}]", Style(color=palette.hex(REMOTE)))
            else:
                out.append(f"[{ref}]", Style(color=palette.hex(LOCAL), bold=True))
            out.append(" ")
        out.append(c.subject, Style(color=palette.hex(PATH)))
        return out

    def filter_text_of(self, node) -> str:
        row: Row | None = node.data
        if row is None or row.kind != "commit":
            return str(node.label)
        c: git.Commit = row.item  # type: ignore[assignment]
        return f"{c.short} {c.author} {' '.join(c.refs)} {c.subject}" if c.oid else ""

    @property
    def chosen_commit(self) -> git.Commit | None:
        """The commit under the bar (read from the bar: its highlight may come later)."""
        row = self.row
        c = row.item if row is not None and row.kind == "commit" else None
        return c if c is not None and c.oid else None  # type: ignore[union-attr,return-value]

    @property
    def graph_width(self) -> int:
        return max((len(c.graph) for c in self.commits), default=1)

    @work(group="git-history", exclusive=True)
    async def reload(self) -> None:
        try:
            self.status = await git.status(self.repo)
            self.remotes = set(await git.remotes(self.repo))
            self.commits = await git.log(self.repo, path=self.path)
        except git.GitError as exc:
            self.state.update(f"[!] {exc}")
            return
        tree = self.git_tree
        keep = self.row.key if self.row is not None else None
        tree.clear()
        tree.guide_depth = 0
        for i, c in enumerate(self.commits):
            tree.root.add_leaf(c.subject or c.graph, Row("commit", c.oid or f"graph:{i}", c))
        if not self.commits:
            tree.root.add_leaf(_('No commits yet'), Row("none", "none"))
        if not tree.put_bar(keep):
            first = tree.first_item()
            if first is not None:
                tree.put_bar(first.data.key)
            else:
                self.focused_row(None)
        count = sum(1 for c in self.commits if c.oid)
        self.show_state(ngettext("{n} commit", "{n} commits", count).format(n=count)
                        + (_(" (the newest)") if count >= 400 else ""))

    remotes: set[str] = set()

    def focused_row(self, row: Row | None) -> None:
        c = row.item if row is not None and row.kind == "commit" else None
        if c is None or not c.oid:  # type: ignore[union-attr]
            self.commit = None
            self.info.update("" if self.commits else _("The repository has no commits yet: Git > Commit makes the first one."))
            return
        self.commit = c  # type: ignore[assignment]
        self.info.update(f"{c.short}  {c.subject}")  # type: ignore[union-attr]
        self.show_details(c)  # type: ignore[arg-type]

    @work(group="git-details", exclusive=True)
    async def show_details(self, c: git.Commit) -> None:
        try:
            info = await git.details(self.repo, c.oid)
        except git.GitError as exc:
            self.info.update(str(exc))
            return
        if self.commit is not c:
            return
        lines = [_("Commit  {oid}").format(oid=c.oid) + "   " + _("Date  {when}").format(when=when(c.time)),
                 _("Author  {who} <{email}>").format(who=c.author, email=c.email)]
        if info.committer and not info.committer.startswith(f"{c.author} <"):
            lines.append(_("Commit by {who}").format(who=info.committer))
        if c.refs:
            lines.append(_("Refs    {refs}").format(refs=", ".join(c.refs)))
        if len(c.parents) > 1:
            lines.append(_("Merge of {parents}").format(parents=" ".join(p[:7] for p in c.parents)))
        lines += ["", *("    " + line if line else "" for line in info.message.splitlines()), ""]
        lines.append(ngettext("{n} file changed:", "{n} files changed:", len(info.files)).format(n=len(info.files)))
        lines += [f"  {code} {path}" for code, path in info.files]
        self.info.update("\n".join(lines))

    def chosen(self, row: Row) -> None:
        self.app.git_action(self, "diff")  # type: ignore[attr-defined]


# ------------------------------------------------------------------ the commit
class MessageView(CodeEditor):
    """The commit's message: Enter starts a new line, Ctrl+Enter commits."""

    COMMIT_KEYS = ("ctrl+enter", "ctrl+j")

    def __init__(self) -> None:
        super().__init__("", path=Path("COMMIT_EDITMSG"))
        self.show_line_numbers = False

    async def _on_key(self, event: events.Key) -> None:
        # the editor's own handler runs after this one (Textual calls each class's): only the dialog's keys here
        if event.key == "escape":  # the editor keeps Esc; in the dialog it cancels
            event.stop()
            event.prevent_default()
            dialog = next((a for a in self.ancestors if isinstance(a, _Dialog)), None)
            if dialog is not None:
                dialog.end_modal(Command.CANCEL)
            return
        if event.key in self.COMMIT_KEYS:
            event.stop()
            event.prevent_default()
            dialog = next((a for a in self.ancestors if isinstance(a, _Dialog) and hasattr(a, "action_commit")), None)
            if dialog is not None:
                dialog.action_commit()


class CommitDialog(_Dialog):
    """The message (its first line, the summary) and what goes in. Ctrl+Enter commits from inside the
    message, where Enter starts a new line. A new commit only: amending is not offered."""

    BINDINGS = [Binding("ctrl+enter,ctrl+j", "commit", show=False)]

    DEFAULT_CSS = """
    CommitDialog { width: 78; height: 20; }
    CommitDialog MessageView { height: 1fr; }
    CommitDialog .cm-what { height: 2; color: $text-muted; background: $surface; }
    CommitDialog .cm-what.-bad { color: $error; }
    CommitDialog CheckBoxes { width: 1fr; }
    """

    def __init__(self, status: git.Status, last_message: str = "", merging: bool = False) -> None:
        super().__init__(title=_('Commit the merge') if merging else _('Commit'))
        self.status = status
        self.merging = merging
        self.last_message = last_message
        self.message = MessageView()
        staged = len(status.area("staged"))
        self.flags = CheckBoxes([_('~S~tage every change first')])
        self.flags.value = 0 if staged else 1
        self.what = Static(self._what(), classes="cm-what", markup=False)
        self.text = ""
        self.stage_all = False

    def _what(self) -> str:
        staged = len(self.status.area("staged"))
        others = len(self.status.changes) - staged
        text = ngettext("{n} file staged", "{n} files staged", staged).format(n=staged)
        if others:
            text += " · " + ngettext("{n} other change", "{n} other changes", others).format(n=others)
        return text + "\n" + _("The first line is the summary; a blank line, then the details.")

    def compose_content(self) -> ComposeResult:
        yield Label(_('~M~essage'), link=self.message)
        yield self.message
        yield self.flags
        yield self.what
        with Horizontal(classes="dlg-buttons"):
            yield Button(_('C~o~mmit'), Command.OK, is_default=True, id="ok")
            yield Button(_('Cancel'), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.message.focus)

    def action_commit(self) -> None:
        self.end_modal(Command.OK)  # valid() still has its say

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        self.stage_all = bool(self.flags.value & 1)
        lines = [line.rstrip() for line in self.message.text.strip().splitlines()]
        self.text = "\n".join(lines)
        problem = ""
        if not self.text:
            problem = _("Write a message: what this commit does, in a line.")
        elif not self.stage_all and not self.merging and not self.status.area("staged"):
            problem = _("Nothing is staged: stage files (Space in Git > Changes) or tick Stage every change first.")
        elif self.status.area("conflicts"):
            problem = _("Some files are in conflict: solve them first.")
        if problem:
            self.what.set_class(True, "-bad")
            self.what.update(f"[!] {problem}")
            return False
        return True


# ------------------------------------------------------------------ the app's part
class GitMixin:
    """The Git menu, its windows, the Explorer's marks and the editors' gutter marks (mixed into the app)."""

    git_state: git.Status | None = None
    _git_timer = None
    _git_bases: dict  # resolved path -> (HEAD's oid, the file as HEAD has it, or None)
    _git_typing: dict  # id(editor) -> the timer that marks it again after typing

    @property
    def git_root(self) -> Path | None:
        folder = self.folder  # type: ignore[attr-defined]
        return git.find_root(folder) if folder is not None else None

    def git_windows(self) -> list[_GitWindow]:
        return [w for w in self.windows() if isinstance(w, _GitWindow)]  # type: ignore[attr-defined]

    def git_log(self) -> GitLogWindow | None:
        return next((w for w in self.windows() if isinstance(w, GitLogWindow)), None)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ the project window's border
    def start_git_watch(self) -> None:
        if self._git_timer is None:
            self._git_timer = self.set_interval(REFRESH, self.refresh_git_state)  # type: ignore[attr-defined]
        self.refresh_git_state()

    @work(group="git-state", exclusive=True)
    async def refresh_git_state(self) -> None:
        root = self.git_root
        if root is None or git.program() is None:
            self.git_status_changed(None)
            return
        try:
            state = await git.status(root, ignored=True)
        except git.GitError:
            state = None
        self.git_status_changed(state, root)
        await self._git_mark_editors(root, state)

    async def _git_mark_editors(self, root: Path, state: git.Status | None) -> None:
        """The gutter marks of every editor of a file in the repository."""
        bases = self.__dict__.setdefault("_git_bases", {})
        for win in self.editors():  # type: ignore[attr-defined]
            if win.path is None or state is None or not state.oid:
                win.editor.set_change_marks({})
                continue
            path = win.path.resolve()
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                win.editor.set_change_marks({})
                continue
            cached = bases.get(path)
            if cached is None or cached[0] != state.oid:
                try:
                    cached = (state.oid, await git.head_text(root, rel))
                except git.GitError:
                    cached = (state.oid, None)
                bases[path] = cached
            self._git_mark(win)

    def _git_mark(self, win) -> None:
        cached = self.__dict__.get("_git_bases", {}).get(win.path.resolve()) if win.path is not None else None
        if cached is None or cached[1] is None:  # not in the last commit (new, or not in the repository)
            win.editor.set_change_marks({})
        else:
            win.editor.set_change_marks(git.line_changes(cached[1], win.editor.text))

    def git_editor_changed(self, editor) -> None:
        """Typing: the gutter marks again, once the keys pause."""
        win = next((w for w in self.editors() if w.editor is editor), None)  # type: ignore[attr-defined]
        if win is None or win.path is None or win.path.resolve() not in self.__dict__.get("_git_bases", {}):
            return
        timers = self.__dict__.setdefault("_git_typing", {})
        old = timers.pop(id(editor), None)
        if old is not None:
            old.stop()
        timers[id(editor)] = self.set_timer(0.4, lambda: self._git_mark(win))  # type: ignore[attr-defined]

    def git_status_changed(self, state: git.Status | None, root: Path | None = None) -> None:
        """The repository's state: the project window's border and its marks (``root`` given:
        the state was read with the ignored files)."""
        self.git_state = state
        project = self.explorer()  # type: ignore[attr-defined]
        self.update_status()  # type: ignore[attr-defined]
        if project is None:
            return
        if state is None:
            project.explorer_tree.set_git({}, set(), set())
        elif root is not None:
            project.explorer_tree.set_git(*git.marks(state, root))
        frames = list(project.query(IndicatorFrame)) if project.is_mounted else []
        if not frames:  # just opened (or closing): its border once it is there
            if project.is_attached:
                self.set_timer(0.2, lambda: self.git_status_changed(self.git_state, root))  # type: ignore[attr-defined]
            return
        frame = frames[0]
        if state is None:
            frame.set_indicator("")
            return
        count = len({c.path for c in state.changes})
        text = where(state)
        if count:
            text += " · " + ngettext("{n} changed", "{n} changed", count).format(n=count)
        frame.set_indicator(text)

    # ------------------------------------------------------------ opening
    async def _git_ready(self) -> Path | None:
        if git.program() is None:
            await self.run_dialog(information(_('Git'), _(  # type: ignore[attr-defined]
                'git was not found: install it (https://git-scm.com) and start Turbodoo again')))
            return None
        root = self.git_root
        if root is None:
            await self.run_dialog(information(_('Git'), _(  # type: ignore[attr-defined]
                'The open folder is not in a git repository (no .git in it or above it). '
                'In a terminal, git init makes one.')))
        return root

    async def open_git(self, kind: type[_GitWindow], **kwargs) -> _GitWindow | None:
        root = await self._git_ready()
        if root is None:
            return None
        view = next((w for w in self.windows() if type(w) is kind  # type: ignore[attr-defined]
                     and all(getattr(w, k, None) == v for k, v in kwargs.items())), None)
        if view is None:
            view = kind(root, number=self.free_number(), **kwargs)  # type: ignore[attr-defined,call-arg]
            self.insert_in_editor_area(view)  # type: ignore[attr-defined]
        else:
            self.raise_window(view)  # type: ignore[attr-defined]
            view.reload()
        return view

    async def git_command(self, command: int) -> None:
        """The Git menu's commands."""
        if command == CM_GIT_CHANGES:
            await self.open_git(GitChangesWindow)
        elif command == CM_GIT_HISTORY:
            await self.open_git(GitHistoryWindow)
        elif command == CM_GIT_FILE_HISTORY:
            path = self._git_file()
            if path is not None:
                await self.open_git(GitHistoryWindow, path=path)
        elif command == CM_GIT_DIFF_FILE:
            path = self._git_file()
            if path is not None:
                await self._git_diff_file(path)
        elif command == CM_GIT_COMMIT:
            if await self._git_ready() is not None:
                self.git_action(None, "commit")

    def _git_file(self) -> str | None:
        from turbodoo.tui.editor import EditorWindow

        root = self.git_root
        win = self.active_editor()  # type: ignore[attr-defined]
        path = win.path if isinstance(win, EditorWindow) else None
        if root is None or path is None:
            self.notify(_('Open a file of the repository first'), timeout=3)  # type: ignore[attr-defined]
            return None
        try:
            return Path(path).resolve().relative_to(root).as_posix()
        except ValueError:
            self.notify(_('{file} is not in the repository').format(file=Path(path).name), timeout=3)  # type: ignore[attr-defined]
            return None

    async def _git_diff_file(self, path: str) -> None:
        root = self.git_root
        assert root is not None
        try:
            if await git.has_commits(root):
                text = await git.capture(["diff", "--no-ext-diff", "HEAD", "--", path], root)
            else:
                text = git.new_file_diff(root, path)
        except git.GitError as exc:
            await self.run_dialog(information(_('Git'), str(exc)))  # type: ignore[attr-defined]
            return
        if not text.strip():
            self.notify(_('{file}: no changes since the last commit').format(file=path), timeout=3)  # type: ignore[attr-defined]
            return
        self._show_diff(_('Diff: {file}').format(file=path), text)

    @work(group="git-show", exclusive=True)
    async def _git_show_commit(self, oid: str) -> None:
        root = self.git_root
        if root is None:
            return
        try:
            text = await git.diff_of_commit(root, oid)
        except git.GitError as exc:
            await self.run_dialog(information(_('Git'), str(exc)))  # type: ignore[attr-defined]
            return
        self._show_diff(_('Commit {oid}').format(oid=oid[:7]), text)

    def on_diff_view_line_chosen(self, message: DiffView.LineChosen) -> None:
        """Enter on a diff's line: the file, at that line."""
        root = self.git_root
        if root is None:
            return
        file = root / message.path
        if not file.is_file():
            self.notify(_('{file} is not there (deleted)').format(file=message.path), timeout=3)  # type: ignore[attr-defined]
            return
        self._git_open_at(file, message.line)

    @work(group="open")
    async def _git_open_at(self, file: Path, line: int) -> None:
        win = await self.open_file(file)  # type: ignore[attr-defined]
        if win is not None:
            win.editor.go_to(max(0, line - 1))
            win.editor.focus()

    def _show_diff(self, title: str, text: str) -> None:
        old = next((w for w in self.windows() if isinstance(w, DiffWindow) and w._title == title), None)  # type: ignore[attr-defined]
        if old is not None:
            old.view.show(text)
            self.raise_window(old)  # type: ignore[attr-defined]
            return
        self.insert_in_editor_area(DiffWindow(title, text, number=self.free_number()))  # type: ignore[attr-defined]

    # ------------------------------------------------------------ actions
    def git_action(self, win: _GitWindow | None, action: str) -> None:
        self._git_action(win, action)

    @work(group="git", exclusive=True)
    async def _git_action(self, win: _GitWindow | None, action: str) -> None:
        root = self.git_root
        if root is None:
            return
        if action == "menu" and win is not None:
            action = await self._git_menu(win)
        try:
            await self._git_do(win, action, root)
        except git.GitError as exc:
            await self.run_dialog(information(_('Git'), str(exc)))  # type: ignore[attr-defined]
        for w in self.git_windows():
            if not w.REMOTE:
                w.reload()
        self.refresh_git_state()
        if win is not None and win.is_attached:
            win.git_tree.focus()
        self.update_status()  # type: ignore[attr-defined]

    async def _git_do(self, win: _GitWindow | None, action: str, root: Path) -> None:
        row = win.row if win is not None else None
        if action == "stage" and isinstance(win, GitChangesWindow) and row is not None:
            if row.kind == "change":
                change: git.Change = row.item  # type: ignore[assignment]
                paths = [change.path] + ([change.orig] if change.orig else [])
                if change.area == "staged":
                    await git.unstage(root, paths)
                else:
                    await git.stage(root, paths)
            elif row.kind == "group":
                changes = win.status.area(row.key)
                paths = [p for c in changes for p in [c.path] + ([c.orig] if c.orig else [])]
                if paths:
                    await (git.unstage if row.key == "staged" else git.stage)(root, paths)
        elif action == "stage_all":
            await git.stage(root, ["."])
        elif action == "unstage_all":
            state = await git.status(root)
            paths = [p for c in state.area("staged") for p in [c.path] + ([c.orig] if c.orig else [])]
            if paths:
                await git.unstage(root, paths)
        elif action == "open" and row is not None and row.kind == "change":
            file = root / row.item.path  # type: ignore[union-attr]
            if file.is_file():
                await self.open_file(file)  # type: ignore[attr-defined]
            else:
                self.notify(_('{file} is not there (deleted)').format(file=row.item.path), timeout=3)  # type: ignore[attr-defined,union-attr]
        elif action == "commit":
            await self._git_commit(root)
        elif action == "diff" and isinstance(win, GitHistoryWindow) and win.chosen_commit is not None:
            c = win.chosen_commit
            text = await git.diff_of_commit(root, c.oid, win.path)
            self._show_diff(_('Commit {oid}').format(oid=c.short), text)
        elif action == "copy" and isinstance(win, GitHistoryWindow) and win.chosen_commit is not None:
            oid = win.chosen_commit.oid
            self.copy_to_clipboard(oid)  # type: ignore[attr-defined]
            self.notify(_('Copied: {oid}').format(oid=oid), timeout=3)  # type: ignore[attr-defined]

    async def _git_menu(self, win: _GitWindow) -> str:
        from textual_vision.menus import Menu, MenuItem as Item, Separator as Sep

        from turbodoo.tui.explorer_ops import LocalMenu

        if isinstance(win, GitChangesWindow):
            items = [
                Item(_('~S~tage / unstage'), CM_GIT_STAGE, _('Space')),
                Item(_('~O~pen the file'), CM_GIT_OPEN, _('Enter')),
                Sep(),
                Item(_('Stage ~e~verything'), CM_GIT_STAGE_ALL),
                Item(_('U~n~stage everything'), CM_GIT_UNSTAGE_ALL),
                Sep(),
                Item(_('~C~ommit...'), CM_GIT_COMMIT, _('Ctrl+K')),
            ]
        else:
            items = [
                Item(_('~D~iff of the commit'), CM_GIT_DIFF, _('Enter')),
                Item(_('~C~opy the hash'), CM_GIT_COPY),
            ]
        tree = win.git_tree
        region = tree.content_region
        at = (region.x + 2, region.y + max(0, tree.cursor_line - tree.scroll_offset.y))
        chosen = await self.push_screen_wait(LocalMenu(Menu(items=items), at))  # type: ignore[attr-defined]
        return {
            CM_GIT_STAGE: "stage", CM_GIT_OPEN: "open", CM_GIT_STAGE_ALL: "stage_all",
            CM_GIT_UNSTAGE_ALL: "unstage_all", CM_GIT_COMMIT: "commit", CM_GIT_DIFF: "diff", CM_GIT_COPY: "copy",
        }.get(chosen, "")

    async def _git_commit(self, root: Path) -> None:
        state = await git.status(root)
        last = await git.last_message(root) if await git.has_commits(root) else ""
        merging = await git.merging(root)  # a merge begun outside Turbodoo: its commit ends it
        dialog = CommitDialog(state, last, merging)
        if merging:
            dialog.flags.value = 0
            dialog.message.load_text(await git.merge_message(root))
        if await self.run_dialog(dialog) != Command.OK:  # type: ignore[attr-defined]
            return
        if dialog.stage_all:
            await git.stage(root, ["."])
        log = self._show_git_log()
        log.add("$ git commit")
        result = await git.commit(root, dialog.text, on_line=log.add)
        log.add(_("[exit code {code}]").format(code=result.code))
        if result.ok:
            first = dialog.text.splitlines()[0]
            self.notify(_('Committed: {summary}').format(summary=first), timeout=3)  # type: ignore[attr-defined]
        else:
            self.raise_window(log)  # type: ignore[attr-defined]
            raise git.GitError(result.output.strip() or _('git commit failed'))

    def _show_git_log(self) -> GitLogWindow:
        log = self.git_log()
        if log is None:
            log = GitLogWindow(number=self.free_number())  # type: ignore[attr-defined]
            self.open_results_window(log)  # type: ignore[attr-defined]  # along the bottom, as Find in files
        return log
