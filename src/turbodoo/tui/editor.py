# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/editor/div_editor.py (DivEditor._render_line,
# DivEditor.reveal_cursor), src/divide/editor/theme.py (editor_theme) and src/divide/ui/windows.py
# (EditorWindow: saved text, dirty state, the close command through the app),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Textual's own tree-sitter grammars instead of Divide's lexers; one fixed Borland theme instead
# of Divide's palettes; no diagnostics, completion, debugger or git marks; the on-disk stamp of
# turbodoo.services.files; the title shows the dirty mark and the cursor's position.
"""The editor: a Textual ``TextArea`` with Python (and other) highlighting, in a Turbo Vision window.

``EditorWindow`` owns one file: the text it was read with (``saved_text``),
the stamp of the file on disk, and its editor. It is *dirty* while the
editor's text differs from the saved one. Saving and closing go through the
app, which asks before losing changes or overwriting a file changed on disk.
"""

from __future__ import annotations

from pathlib import Path

from rich.style import Style
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.geometry import Region, Spacing
from textual.widgets import TextArea
from textual.widgets.text_area import TextAreaTheme
from textual_vision.constants import Command, OptionFlag
from textual_vision.events import CommandMessage
from textual_vision.frame import Frame
from textual_vision.group import TVViewMixin
from textual_vision.window import Window

from turbodoo.services.files import SourceFile, Stamp

LANGUAGES = {".py": "python", ".xml": "xml", ".js": "javascript", ".css": "css", ".scss": "css", ".json": "json",
             ".md": "markdown", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml", ".sql": "sql", ".sh": "bash",
             ".html": "html", ".rst": None, ".csv": None, ".po": None, ".pot": None, ".txt": None}
SELECTION = "turbodoo.selection"  # the selection, drawn over the syntax colours (CodeEditor._render_line)

# Borland's editor colours, in CGA: yellow on blue, white keywords, comments in light grey.
BLUE, YELLOW, WHITE, LGRAY, LCYAN, LGREEN, LMAGENTA, CYAN, LRED, BLACK = (
    "#0000AA", "#FFFF55", "#FFFFFF", "#AAAAAA", "#55FFFF", "#55FF55", "#FF55FF", "#00AAAA", "#FF5555", "#000000")
_SYNTAX = {
    "keyword": WHITE, "keyword.function": WHITE, "keyword.return": WHITE, "keyword.operator": WHITE,
    "conditional": WHITE, "repeat": WHITE, "exception": WHITE, "include": WHITE, "boolean": LCYAN,
    "constant.builtin": LCYAN, "string": LCYAN, "string.documentation": LGRAY, "comment": LGRAY,
    "number": LMAGENTA, "float": LMAGENTA, "function": LGREEN, "method": LGREEN, "class": LGREEN,
    "type.class": LGREEN, "function.call": YELLOW, "method.call": YELLOW, "type": LGREEN, "type.builtin": LCYAN,
    "variable.builtin": LRED, "operator": YELLOW, "punctuation.bracket": YELLOW, "punctuation.delimiter": YELLOW,
    "tag": WHITE, "yaml.field": WHITE, "json.label": WHITE, "heading": WHITE, "css.property": WHITE,
}
THEME = TextAreaTheme(
    name="turbodoo",
    base_style=Style(color=YELLOW, bgcolor=BLUE),
    gutter_style=Style(color=CYAN, bgcolor=BLUE),
    cursor_style=Style(color=BLUE, bgcolor=YELLOW),
    cursor_line_gutter_style=Style(color=WHITE, bgcolor=BLUE),
    bracket_matching_style=Style(color=WHITE, bgcolor=CYAN, bold=True),
    selection_style=Style(color=BLUE, bgcolor=LGRAY),
    syntax_styles={**{k: Style(color=v) for k, v in _SYNTAX.items()}, SELECTION: Style(color=BLUE, bgcolor=LGRAY),
                   "string.documentation": Style(color=LGRAY, italic=True), "comment": Style(color=LGRAY, italic=True)},
)


def language_for(path: Path | None) -> str | None:
    return LANGUAGES.get(path.suffix.lower()) if path is not None else None


class CodeEditor(TextArea, TVViewMixin):
    """One file's text, highlighted, as a selectable Turbo Vision view."""

    DEFAULT_CSS = """
    CodeEditor, CodeEditor:focus { border: none; padding: 0; width: 1fr; height: 1fr; }
    """
    BINDINGS = [Binding("ctrl+a", "select_all", "Select all", show=False)]  # TextArea's ctrl+a is Home

    def __init__(self, text: str, *, path: Path | None) -> None:
        super().__init__(text, language=language_for(path), theme="css", soft_wrap=False, tab_behavior="indent",
                         show_line_numbers=True, max_checkpoints=200)
        self.indent_width = 4
        self.tv_options = OptionFlag.SELECTABLE
        self.register_theme(THEME)
        self.theme = "turbodoo"

    async def _on_key(self, event: events.Key) -> None:
        """Enter keeps the line's indentation (one level more after a ``:``); Esc stays in the editor."""
        if self.read_only:
            return
        if event.key == "enter":
            event.stop()
            event.prevent_default()  # instead of TextArea's plain newline
            start, end = self.selection
            row, column = min(start, end)
            before = self.document.get_line(row)[:column]
            indent = before[: len(before) - len(before.lstrip())]
            if before.rstrip().endswith(":") and not before.lstrip().startswith("#"):
                indent += " " * self.indent_width
            self._replace_via_keyboard("\n" + indent, start, end)
        elif event.key == "escape":
            event.stop()
            event.prevent_default()  # TextArea would move the focus out of the window

    def _render_line(self, y: int):
        """TextArea paints the selection before the syntax colours, so a selected keyword keeps its own
        colour on the selection's background. As Borland's editors do, a block is drawn in the selection's
        colours only: the selection goes last, as one more highlight of its lines."""
        start, end = self.selection
        if start == end:
            return super()._render_line(y)
        try:
            row = self.wrapped_document._offset_to_line_info[y + self.scroll_offset.y][0]
        except (IndexError, KeyError, TypeError):
            return super()._render_line(y)
        (top_row, top_col), (bottom_row, bottom_col) = sorted((start, end))
        if not top_row <= row <= bottom_row:
            return super()._render_line(y)
        text = self.document.get_line(row)
        a = top_col if row == top_row else 0
        b = bottom_col if row == bottom_row else len(text)
        if b <= a:
            return super()._render_line(y)
        spans = self._highlights[row]
        spans.append((len(text[:a].encode()), len(text[:b].encode()), SELECTION))
        try:
            return super()._render_line(y)
        finally:
            spans.pop()

    def reveal_cursor(self) -> None:
        """The cursor in view with its line in the middle, and sideways only as far as needed."""
        self._recompute_cursor_offset()
        x, y = self._cursor_offset
        start_x, start_y = self.wrapped_document.location_to_offset(self.selection.start)
        left, right = x, x + 3
        if start_y == y and abs(start_x - x) + 3 <= self.scrollable_content_region.width - self.gutter_width:
            left, right = min(start_x, x), max(start_x, x) + 3
        self.scroll_to_region(Region(left, y, right - left, 1), spacing=Spacing(right=self.gutter_width),
                              animate=False, force=True)
        self.scroll_to(y=max(0, y - self.scrollable_content_region.height // 2), animate=False, force=True,
                       immediate=True)

    def go_to(self, row: int, column: int = 0, length: int = 0) -> None:
        """Put the cursor at (row, column), selecting ``length`` characters on that line, and show it."""
        row = max(0, min(row, self.document.line_count - 1))
        column = max(0, min(column, len(self.document.get_line(row))))
        end = min(column + length, len(self.document.get_line(row)))
        self.selection = (row, column), (row, end)  # type: ignore[assignment]
        self.call_after_refresh(self.reveal_cursor)


class EditorWindow(Window):
    """An editor for one file of the open folder (or a new, unsaved one)."""

    DEFAULT_CSS = """
    EditorWindow > .tv-window-content { margin: 1 1 1 1; }
    """

    def __init__(self, source: SourceFile, *, root: Path | None) -> None:
        self.path = source.path
        self.root = root
        self.saved_text = source.text
        self.stamp: Stamp | None = source.stamp
        self.editor = CodeEditor(source.text, path=source.path)
        super().__init__(title=self.display_name)

    @property
    def display_name(self) -> str:
        if self.root is not None:
            try:
                return self.path.relative_to(self.root).as_posix()
            except ValueError:
                pass
        return self.path.name

    @property
    def dirty(self) -> bool:
        return self.editor.text != self.saved_text

    def compose(self) -> ComposeResult:
        yield Frame(title=self.title, flags=self.window_flags, active=True)
        with Container(classes="tv-window-content"):
            yield self.editor

    def on_mount(self) -> None:
        self.call_after_refresh(self.refresh_title)

    def refresh_title(self) -> None:
        row, column = self.editor.cursor_location
        self.title = f"{'* ' if self.dirty else ''}{self.display_name}  {row + 1}:{column + 1}"

    def saved(self, source: SourceFile) -> None:
        """The file was written: what is on disk is now the editor's text."""
        self.path = source.path
        self.saved_text = source.text
        self.stamp = source.stamp
        self.refresh_title()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self.refresh_title()
        self.app.editor_changed(self)  # type: ignore[attr-defined]

    def on_text_area_selection_changed(self, event: TextArea.SelectionChanged) -> None:
        self.refresh_title()
        self.app.cursor_moved(self)  # type: ignore[attr-defined]

    def on_command_message(self, message: CommandMessage) -> None:
        # The close icon goes through the app, which asks about unsaved changes.
        if message.command == Command.CLOSE:
            message.stop()
            message.prevent_default()
            self.app.request_close(self)  # type: ignore[attr-defined]
