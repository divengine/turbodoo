# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/editor/div_editor.py (DivEditor._render_line,
# DivEditor.reveal_cursor), src/divide/editor/theme.py (editor_theme) and src/divide/ui/windows.py
# (EditorWindow: saved text, dirty state, the close command through the app),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5; Git's gutter marks from src/divide/ui/windows.py (EditorView.set_change_marks,
# EditorView.render_line, MARGIN_MARKS) at the same commit;
# changes: Textual's own tree-sitter grammars instead of Divide's lexers; the editor colours of every palette
# (editor_theme, all_themes) keyed by Textual's capture names; no diagnostics, completion, debugger or git marks;
# the on-disk stamp of turbodoo.services.files; Enter keeps the indentation; no debugger bars in the gutter.
"""The editor: a Textual ``TextArea`` with Python (and other) highlighting, in a Turbo Vision window.

``EditorWindow`` owns one file: the text it was read with (``saved_text``),
the stamp of the file on disk, and its editor. It is *dirty* while the
editor's text differs from the saved one. Saving and closing go through the
app, which asks before losing changes or overwriting a file changed on disk.
"""

from __future__ import annotations

from pathlib import Path

from rich.segment import Segment
from textual import events
from textual.strip import Strip
from textual.app import ComposeResult
from textual.binding import Binding
from textual.geometry import Region, Spacing
from textual.widgets import TextArea
from textual.widgets.text_area import TextAreaTheme
from textual_vision.constants import Command, OptionFlag
from textual_vision.events import CommandMessage
from textual_vision.group import TVViewMixin

from turbodoo.services.files import SourceFile, Stamp
from turbodoo.tui import themes
from turbodoo.tui.windows import IndicatorFrame, _TVWindow

LANGUAGES = {".py": "python", ".xml": "xml", ".js": "javascript", ".css": "css", ".scss": "css", ".json": "json",
             ".md": "markdown", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml", ".sql": "sql", ".sh": "bash",
             ".html": "html", ".rst": None, ".csv": None, ".po": None, ".pot": None, ".txt": None}
MARGIN_MARKS = {"add": "+", "del": "-", "mod": "~"}  # a line Git sees changed, on a monochrome theme
SELECTION = "turbodoo.selection"  # the selection, drawn over the syntax colours (CodeEditor._render_line)

EDITOR = "editor"


def theme_name(palette: themes.Palette) -> str:
    return f"{palette.name}-{EDITOR}"


def editor_theme(p: themes.Palette) -> TextAreaTheme:
    """The editor of a palette: Borland's yellow on blue in the Borland themes."""
    return TextAreaTheme(
        name=theme_name(p),
        base_style=p.style("editor-text", "editor-bg"),
        gutter_style=p.style("editor-gutter", "editor-bg"),
        cursor_style=p.style("editor-cursor", "editor-cursor-bg"),
        cursor_line_gutter_style=p.style("editor-cursor-line", "editor-bg"),
        bracket_matching_style=p.style("editor-bracket", "editor-bracket-bg", bold=True),
        selection_style=p.style("editor-selection", "editor-selection-bg"),
        syntax_styles={**p.token_styles(), SELECTION: p.style("editor-selection", "editor-selection-bg")},
    )


_all: dict[bool, list[TextAreaTheme]] = {}  # per colour mode (themes.ansi16)


def all_themes() -> list[TextAreaTheme]:
    """Every palette's editor theme (made once per colour mode)."""
    mode = themes.ansi16()
    if mode not in _all:
        _all[mode] = [editor_theme(p) for p in themes.THEMES.values()]
    return _all[mode]


def language_for(path: Path | None) -> str | None:
    return LANGUAGES.get(path.suffix.lower()) if path is not None else None


class CodeEditor(TextArea, TVViewMixin):
    """One file's text, highlighted, as a selectable Turbo Vision view."""

    DEFAULT_CSS = """
    CodeEditor, CodeEditor:focus { border: none; padding: 0; width: 1fr; height: 1fr; }
    """
    BINDINGS = [Binding("ctrl+a", "select_all", "Select all", show=False)]  # TextArea's ctrl+a is Home

    def __init__(self, text: str, *, path: Path | None, read_only: bool = False, classes: str | None = None) -> None:
        super().__init__(text, language=language_for(path), theme="css", soft_wrap=False, tab_behavior="indent",
                         show_line_numbers=True, max_checkpoints=200, read_only=read_only, classes=classes)
        self.indent_width = 4
        self.tv_options = OptionFlag.SELECTABLE
        for theme in all_themes():
            self.register_theme(theme)
        self.apply_palette()
        self.change_rows: dict[int, str] = {}  # git: the rows changed since the last commit (add, mod, del)

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.apply_palette())

    def apply_palette(self) -> None:
        """The colours of the current palette (Options > Colors)."""
        self.theme = theme_name(themes.current())

    def set_path(self, path: Path | None) -> None:
        """The file was renamed or moved (or saved as another): its language may change with it."""
        language = language_for(path)
        if language != self.language:
            self.language = language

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

    def set_change_marks(self, rows: dict[int, str]) -> None:
        """git's marks in the gutter: the line number on green (added), brown (changed) or
        red (lines removed just above)."""
        if rows != self.change_rows:
            self.change_rows = rows
            self.refresh()

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        if not self.change_rows:
            return strip
        try:
            row, section = self.wrapped_document._offset_to_line_info[y + self.scroll_offset.y]
        except (IndexError, TypeError, ValueError):
            return strip
        palette = themes.current()
        change = self.change_rows.get(row) if section == 0 and self.show_line_numbers else None
        if change is None or not self.gutter_width:
            return strip
        gutter = self.gutter_width
        mark = palette.style(f"diff-{change}", f"diff-{change}-bg")
        number = strip.crop(0, gutter - 1)
        number = Strip(list(Segment.apply_style(list(number), post_style=mark)), number.cell_length)
        strip = Strip.join([number, strip.crop(gutter - 1, strip.cell_length)])
        if palette.marks and (glyph := MARGIN_MARKS.get(change)) is not None:
            # hue told these apart: a mark in the margin's last cell tells them on a monochrome theme
            cell = palette.style("editor-gutter", None, bold=True)
            strip = Strip.join([strip.crop(0, gutter - 1), Strip([Segment(glyph, cell)], 1),
                                strip.crop(gutter, strip.cell_length)])
        return strip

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


class EditorWindow(_TVWindow):
    """An editor for one file of the open folder. The bottom border shows ``* 12:5`` (modified, line:column)."""

    def __init__(self, source: SourceFile, *, root: Path | None, number: int = 0) -> None:
        self.path = source.path
        self.root = root
        self.saved_text = source.text
        self.stamp: Stamp | None = source.stamp
        self.editor = CodeEditor(source.text, path=source.path)
        super().__init__(self.display_name, number=number)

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

    def compose_content(self) -> ComposeResult:
        yield self.editor

    def on_mount(self) -> None:
        self.call_after_refresh(self.refresh_indicator)

    def refresh_indicator(self) -> None:
        frame = self.frame  # (not there while the window opens or closes)
        if not isinstance(frame, IndicatorFrame):
            return
        row, column = self.editor.cursor_location
        frame.set_indicator(f"{'*' if self.dirty else ' '} {row + 1}:{column + 1}")

    def relabel(self) -> None:
        self.title = self.display_name

    def moved(self, path: Path) -> None:
        """The file was renamed or moved (Explorer): the window follows it."""
        self.path = path
        self.editor.set_path(path)
        self.relabel()

    def saved(self, source: SourceFile) -> None:
        """The file was written: what is on disk is now the editor's text."""
        if source.path != self.path:
            self.moved(source.path)
        self.saved_text = source.text
        self.stamp = source.stamp
        self.refresh_indicator()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        self.refresh_indicator()
        self.app.editor_changed(self)  # type: ignore[attr-defined]

    def on_text_area_selection_changed(self, event: TextArea.SelectionChanged) -> None:
        self.refresh_indicator()
        self.app.cursor_moved(self)  # type: ignore[attr-defined]

    def on_command_message(self, message: CommandMessage) -> None:
        # The close icon goes through the app, which asks about unsaved changes.
        if message.command == Command.CLOSE:
            message.stop()
            message.prevent_default()
            self.app.request_close(self)  # type: ignore[attr-defined]
