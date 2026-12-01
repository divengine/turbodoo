# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/editor/div_editor.py (DivEditor._render_line,
# DivEditor.reveal_cursor), src/divide/editor/theme.py (editor_theme) and src/divide/ui/windows.py
# (EditorWindow: saved text, dirty state, the close command through the app),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5; Git's gutter marks from src/divide/ui/windows.py (EditorView.set_change_marks,
# EditorView.render_line, MARGIN_MARKS) at the same commit; the language server's completion, signature,
# documentation, Ctrl+click and diagnostics from src/divide/ui/windows.py (EditorView: completing,
# action_complete, _caret_index, update_completion, show_completion, hide_completion, _info, signature_shown,
# show_signature, hide_signature, show_doc, hide_doc, _ask_doc, accept_completion, _refresh_completion,
# _schedule_completion, _on_key, on_text_area_changed, on_text_area_selection_changed, _signature_follow,
# on_blur, on_click) and src/divide/editor/div_editor.py (set_server_diagnostics, diagnostic_at), same commit;
# changes: Textual's own tree-sitter grammars (QWeb and SCSS: turbodoo.tui.grammars) instead of Divide's lexers;
# the editor colours of every palette
# (editor_theme, all_themes) keyed by Textual's capture names; completion from the language server only (no
# Div completion); diagnostics drawn as highlights of TextArea's lines; Ctrl+click goes to the definition;
# the on-disk stamp of turbodoo.services.files; Enter keeps the indentation. The debugger's bars in the gutter from
# src/divide/ui/windows.py (EditorView.set_debug_marks, EditorView.render_line) at
# 0505ed5a5cdcd2dcbaa035cfb711a845dad25e77 (that code is the same as at ecad7e0); changes: a click on a line
# number toggles its breakpoint.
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
from turboframe.ui.windows import IndicatorFrame, _TVWindow

from turbodoo.i18n import _
from turbodoo.services.files import SourceFile, Stamp
from turbodoo.tui import grammars, themes
from turbodoo.tui.completion import CARET, CompletionPopup, CompletionResult, InfoPopup

LANGUAGES = {".py": "python", ".xml": "xml", ".js": "javascript", ".css": "css", ".scss": "scss", ".json": "json",
             ".md": "markdown", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml", ".sql": "sql", ".sh": "bash",
             ".html": "html", ".htm": "html", ".rst": None, ".csv": None, ".po": None, ".pot": None, ".txt": None}
NAVIGABLE = {"xml", "html", "javascript"}  # Ctrl+click follows Odoo's references there (turbodoo.tui.frontend)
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


# Ctrl+Space as terminals report it: NUL (ctrl+@), CSI u (ctrl+space) or xterm's modifyOtherKeys, which also
# gives the character " " (so TextArea would type it); Ctrl+N wherever Ctrl+Space never arrives (#26).
COMPLETE_KEYS = ("ctrl+space", "ctrl+@", "ctrl+n")


class CodeEditor(TextArea, TVViewMixin):
    """One file's text, highlighted, as a selectable Turbo Vision view."""

    DEFAULT_CSS = """
    CodeEditor, CodeEditor:focus { border: none; padding: 0; width: 1fr; height: 1fr; }
    """
    BINDINGS = [
        Binding("ctrl+a", "select_all", "Select all", show=False),  # TextArea's ctrl+a is Home
        Binding("ctrl+space,ctrl+@,ctrl+n", "complete", "Complete", show=False),
    ]

    def __init__(self, text: str, *, path: Path | None, read_only: bool = False, classes: str | None = None) -> None:
        super().__init__(text, language=None, theme="css", soft_wrap=False, tab_behavior="indent",
                         show_line_numbers=True, max_checkpoints=200, read_only=read_only, classes=classes)
        grammars.register(self)  # QWeb in XML and HTML, SCSS (turbodoo.tui.grammars)
        language = self.usable_language(language_for(path))
        if language is not None:  # (a watcher does not run before the editor is mounted)
            self._set_document(text, language)
            self.set_reactive(TextArea.language, language)
        self.indent_width = 4
        self.tv_options = OptionFlag.SELECTABLE
        for theme in all_themes():
            self.register_theme(theme)
        self.apply_palette()
        self.change_rows: dict[int, str] = {}  # git: the rows changed since the last commit (add, mod, del)
        self.breakpoint_rows: set[int] = set()  # the debugger's breakpoints (0-based rows)
        self.execution_row: int | None = None  # the row the debugged program is about to run
        self.diagnostics: list = []  # the language server's (turbodoo.services.lsp.ServerDiagnostic)
        self._diagnostic_spans: dict[int, list[tuple[int, int, str]]] = {}  # row -> (byte start, end, style)
        self._popup: CompletionPopup | None = None
        self._signature: InfoPopup | None = None  # the call's signature, over the line
        self._doc: InfoPopup | None = None  # the documentation of the selected completion
        self._hover: InfoPopup | None = None  # what the server knows about the name under the cursor
        self._typed = False  # the last change came from a key typed here
        self._completion_pending = False
        self._reveal_tries = 0

    @property
    def path(self) -> Path | None:
        """The file this editor shows (its window's)."""
        window = self.parent
        while window is not None and not isinstance(window, EditorWindow):
            window = window.parent
        return window.path if window is not None else None

    @property
    def intelligent(self) -> bool:
        """The language server knows this text: Python, editable, of a file."""
        return self.language == "python" and not self.read_only

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.apply_palette())

    def apply_palette(self) -> None:
        """The colours of the current palette (Options > Colors)."""
        self.theme = theme_name(themes.current())

    def usable_language(self, language: str | None) -> str | None:
        """``language``, or CSS for SCSS when the CSS grammar could not be registered as ``scss``."""
        return "css" if language == "scss" and language not in self._languages else language

    def set_path(self, path: Path | None) -> None:
        """The file was renamed or moved (or saved as another): its language may change with it."""
        language = self.usable_language(language_for(path))
        if language != self.language:
            self.language = language

    async def _on_key(self, event: events.Key) -> None:
        """Enter keeps the line's indentation (one level more after a ``:``); Esc stays in the editor.
        While the completion list shows, Up/Down/PgUp/PgDn move in it, Enter/Tab accept, Esc closes it."""
        if event.key in COMPLETE_KEYS:  # before TextArea, which would type the space some terminals report with it
            event.stop()
            event.prevent_default()
            self.action_complete()
            return
        if self.read_only:
            return
        if self.hover_shown:
            self.hide_hover()
            if event.key == "escape":
                event.stop()
                event.prevent_default()
                return
        if self.completing:
            assert self._popup is not None
            moves = {"up": (self._popup.move, -1), "down": (self._popup.move, 1),
                     "pageup": (self._popup.page, -1), "pagedown": (self._popup.page, 1)}
            if event.key in moves:
                method, delta = moves[event.key]
                method(delta)
                self._ask_doc()
            elif event.key in ("enter", "tab"):
                self.accept_completion()
            elif event.key == "escape":
                self.hide_completion()
            else:
                if event.is_printable or event.key == "backspace":
                    self._typed = True
                return
            event.stop()
            event.prevent_default()
            return
        if event.key == "escape" and self.signature_shown:
            self.hide_signature()
            event.stop()
            event.prevent_default()
            return
        if event.is_printable or event.key == "backspace":
            self._typed = True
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
        """The language server's diagnostics are drawn over the syntax colours, as more highlights of their
        lines. TextArea paints the selection before the syntax colours, so a selected keyword keeps its own
        colour on the selection's background; as Borland's editors do, a block is drawn in the selection's
        colours only: the selection goes last, as one more highlight of its lines."""
        try:
            row = self.wrapped_document._offset_to_line_info[y + self.scroll_offset.y][0]
        except (IndexError, KeyError, TypeError):
            return super()._render_line(y)
        extra = list(self._diagnostic_spans.get(row, ()))
        start, end = self.selection
        if start != end:
            (top_row, top_col), (bottom_row, bottom_col) = sorted((start, end))
            if top_row <= row <= bottom_row:
                text = self.document.get_line(row)
                a = top_col if row == top_row else 0
                b = bottom_col if row == bottom_row else len(text)
                if b > a:
                    extra.append((len(text[:a].encode()), len(text[:b].encode()), SELECTION))
        if not extra:
            return super()._render_line(y)
        spans = self._highlights[row]
        spans.extend(extra)
        try:
            return super()._render_line(y)
        finally:
            del spans[len(spans) - len(extra):]

    # ------------------------------------------------------------ diagnostics
    def set_diagnostics(self, diagnostics: list) -> None:
        """The language server's errors and warnings (offsets into the text), underlined in their colours."""
        self.diagnostics = list(diagnostics)
        spans: dict[int, list[tuple[int, int, str]]] = {}
        doc = self.document
        for d in self.diagnostics:
            (row, col), (end_row, end_col) = doc.get_location_from_index(d.start), doc.get_location_from_index(d.end)
            for r in range(row, min(end_row, doc.line_count - 1) + 1):
                line = doc.get_line(r)
                a = col if r == row else 0
                b = end_col if r == end_row else len(line)
                if b <= a:
                    b = min(len(line), a + 1) if r == row else a
                if b > a:
                    spans.setdefault(r, []).append((len(line[:a].encode()), len(line[:b].encode()),
                                                    f"diag.{d.severity}"))
        self._diagnostic_spans = spans
        self.refresh()

    def diagnostic_at(self, row: int, column: int):
        """The diagnostic under (row, column), else the first one of the row."""
        offset = self.document.get_index_from_location((row, column))
        on_row = []
        for d in self.diagnostics:
            if d.start <= offset <= d.end:
                return d
            if self.document.get_location_from_index(d.start)[0] == row:
                on_row.append(d)
        return on_row[0] if on_row else None

    # ------------------------------------------------------------ completion
    @property
    def completing(self) -> bool:
        return self._popup is not None and self._popup.display and self._popup.result is not None

    def action_complete(self) -> None:
        """Ctrl+Space, Ctrl+N or Edit > Complete: the list now, or a message saying why there is none."""
        if not self.intelligent:
            self.app.notify(_("Completion is for Python files that can be edited."), timeout=3)
            return
        self.update_completion(explicit=True)

    def _caret_index(self) -> int | None:
        sel = self.selection
        if sel.start != sel.end:
            return None
        return self.document.get_index_from_location(sel.end)

    def update_completion(self, explicit: bool = False) -> None:
        """Asked to the language server; the answer comes back in show_completion."""
        provider = getattr(self.app, "lsp_complete", None)
        if provider is None or not self.intelligent or self._caret_index() is None:
            self.hide_completion()
        else:
            provider(self, explicit)

    def show_completion(self, result: CompletionResult | None, explicit: bool) -> None:
        if result is None or not result.items or not self.has_focus:
            self.hide_completion()
            return
        if self._popup is None or not self._popup.is_attached:
            self._popup = CompletionPopup(self)
            self.screen.mount(self._popup)
        x, y = self.cursor_screen_offset
        self._popup.show(result, explicit=explicit, at=(x - len(result.prefix), y), screen_size=tuple(self.screen.size))
        self._ask_doc()

    def hide_completion(self) -> None:
        if self._popup is not None:
            self._popup.result = None
            self._popup.display = False
        self.hide_doc()

    def _info(self, which: str) -> InfoPopup:
        popup = getattr(self, "_" + which)
        if popup is None or not popup.is_attached:
            popup = InfoPopup(which)
            setattr(self, "_" + which, popup)
            self.screen.mount(popup)
        return popup

    @property
    def signature_shown(self) -> bool:
        return self._signature is not None and self._signature.display and bool(self._signature.lines)

    def show_signature(self, lines: list[str], mark: tuple[int, int, int] | None) -> None:
        """Over the cursor's line (under it when there is no room above)."""
        if not self.has_focus:
            return
        popup = self._info("signature")
        x, y = self.cursor_screen_offset
        width, height = len(max(lines, key=len)) + 4, len(lines) + 2
        sw, sh = self.screen.size
        top = y - height if y - height >= 1 else y + 1
        popup.show(lines, x=min(max(0, x - 2), max(0, sw - width - 2)), y=min(top, max(0, sh - height - 1)), mark=mark)

    def hide_signature(self) -> None:
        if self._signature is not None:
            self._signature.hide()

    def show_doc(self, lines: list[str]) -> None:
        """Beside the completion list (on its left when there is no room on its right)."""
        if not self.completing or not lines:
            self.hide_doc()
            return
        popup = self._info("doc")
        assert self._popup is not None
        px, py = int(self._popup.styles.offset.x.value), int(self._popup.styles.offset.y.value)
        pw = int(self._popup.styles.width.value)
        width = len(max(lines, key=len)) + 4
        sw, sh = self.screen.size
        x = px + pw + 2
        if x + width > sw:
            x = px - width - 1
        if x < 0:
            x = max(0, sw - width - 2)
        popup.show(lines, x=x, y=min(py, max(0, sh - len(lines) - 3)))

    @property
    def hover_shown(self) -> bool:
        return self._hover is not None and self._hover.display and bool(self._hover.lines)

    def show_hover(self, lines: list[str]) -> None:
        """Under the cursor's line (over it when there is no room below); any key or move closes it."""
        if not lines:
            return
        popup = self._info("hover")
        x, y = self.cursor_screen_offset
        width, height = len(max(lines, key=len)) + 4, len(lines) + 2
        sw, sh = self.screen.size
        top = y + 1 if y + 1 + height <= sh - 1 else max(1, y - height)
        popup.show(lines, x=min(max(0, x - 2), max(0, sw - width - 2)), y=top)

    def hide_hover(self) -> None:
        if self._hover is not None:
            self._hover.hide()

    def hide_doc(self) -> None:
        if self._doc is not None:
            self._doc.hide()

    def _ask_doc(self) -> None:
        """The selected completion changed: its documentation, when the server knows it."""
        item = self._popup.selected if self._popup is not None and self.completing else None
        provider = getattr(self.app, "lsp_document", None)
        if item is None or item.data is None or provider is None:
            self.hide_doc()
            return
        provider(self, item)

    def accept_completion(self) -> None:
        popup = self._popup
        item = popup.selected if popup is not None else None
        result = popup.result if popup is not None else None
        self.hide_completion()
        offset = self._caret_index()
        if item is None or result is None or offset is None or result.start > offset:
            return
        insert = item.insert
        caret = insert.find(CARET)
        insert = insert.replace(CARET, "")
        after = item.after if item.after and not self.text.startswith(item.after, offset) else ""
        doc = self.document
        self.replace(insert + after, doc.get_location_from_index(result.start), doc.get_location_from_index(offset))
        cursor = result.start + (caret if caret >= 0 else len(insert))
        # other edits that come with the item (an import line): before the word only, from the last to the
        # first, inserts at one place in the server's order
        extra = [(i, e) for i, e in enumerate(item.extra) if e[1] <= result.start]
        for _order, (start, end, text) in sorted(extra, key=lambda pair: (-pair[1][0], -pair[0])):
            self.replace(text, doc.get_location_from_index(start), doc.get_location_from_index(end))
            cursor += len(text) - (end - start)
        self.move_cursor(doc.get_location_from_index(cursor))
        self._typed = False
        if item.retrigger:
            self.call_after_refresh(self.update_completion, True)

    def _refresh_completion(self) -> None:
        self._completion_pending = False
        typed, self._typed = self._typed, False
        if self.completing:
            self.update_completion(self._popup.explicit)  # type: ignore[union-attr]
        elif typed:
            self.update_completion(explicit=False)

    def _schedule_completion(self) -> None:
        if not self._completion_pending and (self._typed or self.completing):
            self._completion_pending = True
            self.call_after_refresh(self._refresh_completion)

    def on_text_area_changed(self) -> None:
        if self.intelligent:
            self._schedule_completion()
            self._signature_follow()

    def on_text_area_selection_changed(self) -> None:
        self.hide_hover()
        if self.intelligent:
            self._schedule_completion()
            if self.signature_shown:
                self._signature_follow()

    def _signature_follow(self) -> None:
        hook = getattr(self.app, "lsp_signature_changed", None)
        if hook is not None:
            hook(self)

    def on_blur(self) -> None:
        self.hide_completion()
        self.hide_signature()
        self.hide_hover()

    def on_click(self, event: events.Click) -> None:
        """Ctrl+click goes to the definition, after the click has placed the cursor (where the terminal
        reports the Ctrl key with the mouse: F12 always does the same). A click on a line number toggles
        the line's breakpoint (Ctrl+F8 does the same at the cursor)."""
        if (event.ctrl and (self.intelligent or self.language in NAVIGABLE)
                and hasattr(self.app, "lsp_go_to_definition")):
            self.call_after_refresh(self.app.lsp_go_to_definition, self)
        elif (self.language == "python" and self.show_line_numbers and 0 <= event.x < self.gutter_width
              and hasattr(self.app, "toggle_breakpoint_at")):
            # a click on a line's number sets (or removes) its breakpoint
            try:
                row = self.wrapped_document._offset_to_line_info[event.y + self.scroll_offset.y][0]
            except (IndexError, TypeError, ValueError):
                return
            self.app.toggle_breakpoint_at(self, row)

    def set_change_marks(self, rows: dict[int, str]) -> None:
        """git's marks in the gutter: the line number on green (added), brown (changed) or
        red (lines removed just above)."""
        if rows != self.change_rows:
            self.change_rows = rows
            self.refresh()

    def set_debug_marks(self, breakpoints: set[int], execution: int | None) -> None:
        """The debugger's bars: the breakpoints' rows in red, the row about to run in cyan (0-based rows)."""
        if breakpoints != self.breakpoint_rows or execution != self.execution_row:
            self.breakpoint_rows = set(breakpoints)
            self.execution_row = execution
            self.refresh()

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        if not self.breakpoint_rows and self.execution_row is None and not self.change_rows:
            return strip
        try:
            row, section = self.wrapped_document._offset_to_line_info[y + self.scroll_offset.y]
        except (IndexError, TypeError, ValueError):
            return strip
        palette = themes.current()
        change = self.change_rows.get(row) if section == 0 and self.show_line_numbers else None
        if change is not None and self.gutter_width:
            gutter = self.gutter_width
            mark = palette.style(f"diff-{change}", f"diff-{change}-bg")
            number = strip.crop(0, gutter - 1)
            number = Strip(list(Segment.apply_style(list(number), post_style=mark)), number.cell_length)
            strip = Strip.join([number, strip.crop(gutter - 1, strip.cell_length)])
        if row == self.execution_row:
            style = palette.style("execution", "execution-bg")
        elif row in self.breakpoint_rows:
            style = palette.style("breakpoint", "breakpoint-bg")
        else:
            style = None
        if palette.marks and section == 0 and self.gutter_width:
            # hue told these apart: a mark in the margin's last cell tells them on a monochrome theme
            glyph = ("►" if row == self.execution_row else "■" if row in self.breakpoint_rows
                     else MARGIN_MARKS.get(change) if change is not None else None)
            if glyph is not None:
                gutter = self.gutter_width
                cell = palette.style("editor-gutter" if style is None else "execution" if row == self.execution_row
                                     else "breakpoint",
                                     None if style is None else "execution-bg" if row == self.execution_row
                                     else "breakpoint-bg", bold=True)
                strip = Strip.join([strip.crop(0, gutter - 1), Strip([Segment(glyph, cell)], 1),
                                    strip.crop(gutter, strip.cell_length)])
        if style is None or not self.gutter_width:
            return strip
        gutter = self.gutter_width
        code = strip.crop(gutter, strip.cell_length)
        code = Strip(list(Segment.apply_style(list(code), post_style=style)), code.cell_length)
        return Strip.join([strip.crop(0, gutter), code])

    def reveal_cursor(self) -> None:
        """The cursor in view with its line in the middle, and sideways only as far as needed."""
        if self.scrollable_content_region.width <= self.gutter_width + 3 and self._reveal_tries < 20:
            # a window just opened has no width yet: scrolled now, it would scroll sideways to the cursor
            self._reveal_tries += 1
            self.set_timer(0.05, self.reveal_cursor)
            return
        self._reveal_tries = 0
        self._recompute_cursor_offset()
        x, y = self._cursor_offset
        start_x, start_y = self.wrapped_document.location_to_offset(self.selection.start)
        left, right = x, x + 3
        if start_y == y and abs(start_x - x) + 3 <= self.scrollable_content_region.width - self.gutter_width:
            left, right = min(start_x, x), max(start_x, x) + 3
        if right <= self.scrollable_content_region.width - self.gutter_width:
            self.scroll_to(x=0, animate=False, force=True, immediate=True)  # it fits from the line's start
        else:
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
