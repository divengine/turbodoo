# SPDX-License-Identifier: GPL-3.0-or-later
"""The Turbodoo desktop: open a folder of Odoo addons, explore it, edit and save its Python files.

Keys (also shown in the menus and the status line):

=============  =====================================================
F10            the menu bar (Left/Right walk it, Enter or Down open)
Alt+letter     the menu of that letter (Alt+F File, Alt+S Search...)
Ctrl+O         File > Open Folder
F3             File > Open File
F2, Ctrl+S     File > Save
Ctrl+F         Search > Find;  Ctrl+L  Search > Search Again
Ctrl+G         Search > Go to Line
F6             Window > Next (Explorer, editors, Outline)
Ctrl+B, Alt+O  Window > Explorer, Window > Outline
Alt+F3         close the active window (asking about unsaved changes)
F1             Help > About
Alt+X          exit (asking about unsaved changes)
=============  =====================================================

The desktop has the Explorer at the left, the editors in the middle and the
Outline at the right. Every command goes through ``run_command``: menus, the
status line and key bindings post a ``CommandMessage`` and ``COMMANDS`` names
what they may ask for. While a dialog is open it owns the keyboard.
"""

from __future__ import annotations

from pathlib import Path

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.events import DescendantFocus
from textual.widgets import DirectoryTree, Static
from textual_vision.app import Application
from textual_vision.constants import Command, WindowFlag
from textual_vision.events import CommandMessage
from textual_vision.frame import Frame
from textual_vision.menus import Menu, MenuItem, SubMenu
from textual_vision.status_line import StatusDef, StatusItem
from textual_vision.window import Window

from turbodoo.core.about import about_lines
from turbodoo.core.pysymbols import Symbol
from turbodoo.core.search import SearchError, SearchOptions, compile_pattern, find_wrapping
from turbodoo.i18n import _
from turbodoo.services.about import about
from turbodoo.services.files import ChangedOnDisk, FileProblem, read_source, write_source
from turbodoo.tui.compat import fix_alt_keys
from turbodoo.tui.dialogs import (
    DialogScreen,
    FileDialog,
    GotoLineDialog,
    MessageBox,
    SearchDialog,
    about_box,
    information,
    overwrite_changed,
    save_changes,
    shown_path,
)
from turbodoo.tui.editor import EditorWindow, language_for
from turbodoo.tui.explorer import ExplorerTree, ExplorerWindow
from turbodoo.tui.outline import REDO_AFTER, OutlineWindow

(CM_ABOUT, CM_WELCOME, CM_OPEN_FOLDER, CM_OPEN_FILE, CM_SAVE, CM_SAVE_AS, CM_SAVE_ALL, CM_FIND, CM_FIND_AGAIN,
 CM_GOTO_LINE, CM_EXPLORER, CM_OUTLINE, CM_NEXT, CM_UNDO, CM_REDO) = (Command.USER + n for n in range(1, 16))

# The names key bindings use, and the commands they post.
COMMANDS: dict[str, int] = {
    "QUIT": Command.QUIT, "CLOSE": Command.CLOSE, "ABOUT": CM_ABOUT, "WELCOME": CM_WELCOME,
    "OPEN_FOLDER": CM_OPEN_FOLDER, "OPEN_FILE": CM_OPEN_FILE, "SAVE": CM_SAVE, "FIND": CM_FIND,
    "FIND_AGAIN": CM_FIND_AGAIN, "GOTO_LINE": CM_GOTO_LINE, "EXPLORER": CM_EXPLORER, "OUTLINE": CM_OUTLINE,
    "NEXT": CM_NEXT,
}

THEME = "turbo-pascal"  # one of textual-vision's own themes
EXPLORER_WIDTH, OUTLINE_WIDTH = 32, 36


def addons_root(file: Path) -> Path:
    """The folder to open for ``file``: the folder holding its Odoo addon (the one with ``__manifest__.py``),
    or else the file's own folder."""
    for folder in file.parents:
        if (folder / "__manifest__.py").is_file():
            return folder.parent
        if (folder / ".git").exists():
            break
    return file.parent


class WelcomeWindow(Window):
    """What Turbodoo shows when it starts without a folder: who it is, and the keys to go on."""

    DEFAULT_CSS = """
    WelcomeWindow { width: 64; height: 12; offset: 2 1; }
    WelcomeWindow > .tv-window-content { margin: 1 2; }
    WelcomeWindow Static { width: 1fr; height: auto; }
    WelcomeWindow #welcome-keys { margin-top: 1; }
    """

    def __init__(self, lines: list[str]) -> None:
        super().__init__(title=_("Welcome"), flags=WindowFlag.MOVE | WindowFlag.CLOSE)
        self.number = 1
        self._lines = lines

    def compose(self) -> ComposeResult:
        yield Frame(title=self.title, flags=self.window_flags, active=True)
        with Container(classes="tv-window-content"):
            yield Static("\n".join(self._lines), id="welcome-text", markup=False)
            yield Static(_("Ctrl+O open a folder   F10 menu   F1 about\nAlt+F3 close   Alt+X exit"),
                         id="welcome-keys", markup=False)


class TurbodooApp(Application):
    TITLE = "Turbodoo"
    ENABLE_COMMAND_PALETTE = False  # Textual's own palette (Ctrl+P) is not Turbo Vision's

    BINDINGS = [
        # priority: they must work whatever widget has the focus (the editor binds some of these keys)
        Binding("alt+x", "command('QUIT')", "Exit", show=False, priority=True),
        Binding("alt+f3", "command('CLOSE')", "Close", show=False, priority=True),
        Binding("f1", "command('ABOUT')", "About", show=False, priority=True),
        Binding("ctrl+o", "command('OPEN_FOLDER')", "Open folder", show=False, priority=True),
        Binding("f3", "command('OPEN_FILE')", "Open file", show=False, priority=True),
        Binding("f2,ctrl+s", "command('SAVE')", "Save", show=False, priority=True),
        Binding("ctrl+f", "command('FIND')", "Find", show=False, priority=True),
        Binding("ctrl+l", "command('FIND_AGAIN')", "Search again", show=False, priority=True),
        Binding("ctrl+g", "command('GOTO_LINE')", "Go to line", show=False, priority=True),
        Binding("f6", "command('NEXT')", "Next window", show=False, priority=True),
        Binding("ctrl+b", "command('EXPLORER')", "Explorer", show=False, priority=True),
        Binding("alt+o", "command('OUTLINE')", "Outline", show=False, priority=True),
    ]

    def __init__(self, path: Path | None = None) -> None:
        fix_alt_keys()  # the TUI's own terminal compatibility (turbodoo.tui.compat)
        super().__init__(theme=THEME)
        self.start_path = path
        self.folder: Path | None = None
        self.search_text = ""
        self.search_options = SearchOptions()
        self._outline_timer = None
        self._outline_window: OutlineWindow | None = None

    # ------------------------------------------------------------ the shell
    def init_menu_bar(self) -> Menu:
        return Menu(items=[
            SubMenu(_("~F~ile"),
                    MenuItem(_("Open ~F~older..."), CM_OPEN_FOLDER, "Ctrl+O"),
                    MenuItem(_("~O~pen File..."), CM_OPEN_FILE, "F3"),
                    MenuItem(_("~S~ave"), CM_SAVE, "F2"),
                    MenuItem(_("Save ~a~s..."), CM_SAVE_AS),
                    MenuItem(_("Save a~l~l"), CM_SAVE_ALL),
                    MenuItem(_("E~x~it"), Command.QUIT, "Alt+X")),
            SubMenu(_("~E~dit"),
                    MenuItem(_("~U~ndo"), CM_UNDO, "Ctrl+Z"),
                    MenuItem(_("~R~edo"), CM_REDO, "Ctrl+Y")),
            SubMenu(_("~S~earch"),
                    MenuItem(_("~F~ind..."), CM_FIND, "Ctrl+F"),
                    MenuItem(_("~S~earch again"), CM_FIND_AGAIN, "Ctrl+L"),
                    MenuItem(_("~G~o to line number..."), CM_GOTO_LINE, "Ctrl+G")),
            SubMenu(_("~W~indow"),
                    MenuItem(_("~E~xplorer"), CM_EXPLORER, "Ctrl+B"),
                    MenuItem(_("~O~utline"), CM_OUTLINE, "Alt+O"),
                    MenuItem(_("~N~ext"), CM_NEXT, "F6"),
                    MenuItem(_("~C~lose"), Command.CLOSE, "Alt+F3"),
                    MenuItem(_("~W~elcome"), CM_WELCOME)),
            SubMenu(_("~H~elp"),
                    MenuItem(_("~A~bout..."), CM_ABOUT, "F1")),
        ])

    def init_status_line(self) -> list[StatusDef]:
        return [StatusDef(0, 0xFFFF, [
            StatusItem(_("~F2~ Save"), "f2", CM_SAVE),
            StatusItem(_("~F3~ Open"), "f3", CM_OPEN_FILE),
            StatusItem(_("~Ctrl+F~ Find"), "ctrl+f", CM_FIND),
            StatusItem(_("~F6~ Next"), "f6", CM_NEXT),
            StatusItem(_("~F10~ Menu"), "f10", Command.MENU),
            StatusItem(_("~Alt+X~ Exit"), "alt+x", Command.QUIT),
        ])]

    def on_mount(self) -> None:
        if self.start_path is None:
            self.show_welcome()
        else:
            self.run_command(CM_OPEN_FOLDER, self.start_path)

    def on_resize(self) -> None:
        self.call_after_refresh(self.layout_windows)

    # ------------------------------------------------------------ windows
    def windows(self) -> list[Window]:
        return list(self.desktop.query(Window)) if self.desktop is not None else []

    def editors(self) -> list[EditorWindow]:
        return [w for w in self.windows() if isinstance(w, EditorWindow)]

    def explorer(self) -> ExplorerWindow | None:
        return next((w for w in self.windows() if isinstance(w, ExplorerWindow)), None)

    def outline(self) -> OutlineWindow | None:
        return next((w for w in self.windows() if isinstance(w, OutlineWindow)), None)

    def active_window(self) -> Window | None:
        current = self.desktop.current if self.desktop is not None else None
        return current if isinstance(current, Window) else None

    def active_editor(self) -> EditorWindow | None:
        window = self.active_window()
        if isinstance(window, EditorWindow):
            return window
        outline = self.outline()
        if outline is not None and outline.source in self.editors():
            return outline.source
        editors = self.editors()
        return editors[-1] if editors else None

    def editor_for(self, path: Path) -> EditorWindow | None:
        return next((w for w in self.editors() if w.path == path), None)

    def open_text(self, path: Path) -> str | None:
        """The text of ``path`` in its editor, unsaved changes included (the Explorer's symbols)."""
        window = self.editor_for(path)
        return window.editor.text if window is not None else None

    def raise_window(self, window: Window) -> None:
        self.desktop.current = window
        self.call_after_refresh(self._sync_frames)
        self.set_timer(0.1, self._sync_frames)  # a window mounted in the same moment draws its frame later

    def _sync_frames(self) -> None:
        """Only the active window has the double frame (a window mounted meanwhile starts active)."""
        current = self.active_window()
        for window in self.windows():
            if window.frame is not None:
                window.frame.active = window is current

    def regions(self) -> dict[str, tuple[int, int, int, int]]:
        """(x, y, width, height) of the Explorer, the editors and the Outline on the desktop."""
        width = self.desktop.size.width or self.size.width or 100
        height = self.desktop.size.height or max(self.size.height - 2, 10)
        explorer = EXPLORER_WIDTH if self.explorer() is not None and width >= 70 else 0
        outline = OUTLINE_WIDTH if self.outline() is not None and width - explorer >= 70 else 0
        middle = max(20, width - explorer - outline)
        return {"explorer": (0, 0, explorer or EXPLORER_WIDTH, height), "editor": (explorer, 0, middle, height),
                "outline": (width - (outline or OUTLINE_WIDTH), 0, outline or OUTLINE_WIDTH, height)}

    def _place(self, window: Window, region: tuple[int, int, int, int]) -> None:
        if window.zoomed:
            return
        x, y, width, height = region
        window.styles.offset = (x, y)
        window.styles.width = width
        window.styles.height = height

    def layout_windows(self) -> None:
        if self.desktop is None:
            return
        regions = self.regions()
        for window in self.windows():
            if isinstance(window, ExplorerWindow):
                self._place(window, regions["explorer"])
            elif isinstance(window, OutlineWindow):
                self._place(window, regions["outline"])
            elif isinstance(window, EditorWindow):
                self._place(window, regions["editor"])

    def show_welcome(self) -> WelcomeWindow:
        for window in self.windows():
            if isinstance(window, WelcomeWindow):
                self.raise_window(window)
                return window
        window = WelcomeWindow(about_lines(about()))
        self.insert_window(window)
        self.call_after_refresh(self._sync_frames)
        return window

    def show_explorer(self) -> None:
        window = self.explorer()
        if window is None:
            if self.folder is None:
                return
            window = ExplorerWindow(self.folder)
            self.insert_window(window)
            self.layout_windows()
        self.raise_window(window)

    def show_outline(self, focus: bool = True) -> OutlineWindow:
        window = self.outline()
        if window is None:
            window = OutlineWindow()
            current = self.active_window()
            self.insert_window(window)
            self.layout_windows()
            window.load(self.active_editor())
            if not focus and current is not None:
                self.raise_window(current)
        if focus:
            self.raise_window(window)
        return window

    def next_window(self) -> None:
        windows = [w for w in self.windows() if w.is_mounted]
        if len(windows) < 2:
            return
        current = self.active_window()
        index = windows.index(current) if current in windows else -1
        self.raise_window(windows[(index + 1) % len(windows)])

    def on_descendant_focus(self, event: DescendantFocus) -> None:
        """A window became active: the Outline follows the editor that did."""
        node = event.widget
        while node is not None and not isinstance(node, Window):
            node = node.parent
        self._sync_frames()
        outline = self.outline()
        if isinstance(node, EditorWindow) and outline is not None and outline.source is not node:
            self._stop_outline_timer()
            outline.load(node)

    # ------------------------------------------------------------ the editor's events
    def editor_changed(self, window: EditorWindow) -> None:
        """Typing: the Outline and the Explorer's symbols are redone once the keys stop."""
        self._stop_outline_timer()
        self._outline_timer = self.set_timer(REDO_AFTER, lambda: self._redo_symbols(window))

    def _stop_outline_timer(self) -> None:
        if self._outline_timer is not None:
            self._outline_timer.stop()
            self._outline_timer = None

    def _redo_symbols(self, window: EditorWindow) -> None:
        self._outline_timer = None
        if not window.is_mounted:
            return
        try:
            outline = self.outline()
            if outline is not None and outline.source is window and outline.text != window.editor.text:
                outline.load(window)
            explorer = self.explorer()
            if explorer is not None:
                explorer.explorer_tree.refresh_members(window.path)
        except Exception as exc:  # noqa: BLE001 - the symbols are a view: a failure must not end the editing
            self.log.error(f"symbols of {window.path}: {exc!r}")
            self.notify(_("The symbols could not be updated: {error}").format(error=exc), severity="warning")

    def cursor_moved(self, window: EditorWindow) -> None:
        outline = self.outline()
        if outline is not None and outline.source is window and outline.text == window.editor.text:
            outline.follow_cursor(window.editor.cursor_location[0])

    def go_to_symbol(self, window: EditorWindow, symbol: Symbol) -> None:
        self.raise_window(window)
        window.editor.go_to(symbol.row, symbol.column, len(symbol.name))
        window.editor.focus()

    def on_directory_tree_file_selected(self, message: DirectoryTree.FileSelected) -> None:
        message.stop()
        self.run_command(CM_OPEN_FILE, message.path)

    def on_explorer_tree_member_selected(self, message: ExplorerTree.MemberSelected) -> None:
        message.stop()
        self.open_at(message.path, message.symbol)

    @work(group="open")
    async def open_at(self, path: Path, symbol: Symbol) -> None:
        window = await self.open_file(path)
        if window is not None:
            self.go_to_symbol(window, symbol)

    def request_close(self, window: Window) -> None:
        self.run_command(Command.CLOSE, window)

    # ------------------------------------------------------------ files
    async def open_folder(self, path: Path) -> bool:
        """``path`` becomes the folder: the editors of the one before close (asking about unsaved changes)."""
        path = path.expanduser().resolve()
        if path.is_file():
            folder, first = addons_root(path), path
        else:
            folder, first = path, None
        if not folder.is_dir():
            await self.run_dialog(information(_("Open Folder"), _("{path} is not a folder").format(
                path=shown_path(folder))))
            return False
        if folder != self.folder:
            for window in self.editors():
                if not await self.close_editor(window):
                    return False
            for window in self.windows():
                if isinstance(window, (ExplorerWindow, WelcomeWindow)):
                    window.close()
            self.folder = folder
            self.sub_title = shown_path(folder)
            self.insert_window(ExplorerWindow(folder))
            self.show_outline(focus=False)
            self.call_after_refresh(self.layout_windows)
        else:
            self.show_explorer()
        if first is not None:
            await self.open_file(first)
        else:
            self.show_explorer()
        return True

    async def open_file(self, path: Path) -> EditorWindow | None:
        path = path.resolve()
        window = self.editor_for(path)
        if window is None:
            try:
                source = read_source(path)
            except FileProblem as exc:
                await self.run_dialog(information(_("Open File"), str(exc)))
                return None
            window = EditorWindow(source, root=self.folder)
            self.insert_window(window)
            self.layout_windows()
            outline = self.outline()
            if outline is not None:
                outline.load(window)
        self.raise_window(window)
        return window

    async def save(self, window: EditorWindow, path: Path | None = None) -> bool:
        """Write the editor's text. Asks before overwriting a file another program changed."""
        target = path or window.path
        new_place = target != window.path
        text = window.editor.text
        try:
            try:
                source = write_source(target, text, expected=None if new_place else window.stamp,
                                      overwrite=new_place)
            except ChangedOnDisk:
                if await self.run_dialog(overwrite_changed(target.name)) != Command.YES:
                    return False
                source = write_source(target, text, expected=window.stamp, overwrite=True)
        except FileProblem as exc:
            await self.run_dialog(information(_("Save"), str(exc)))
            return False
        window.saved(source)
        if new_place:
            window.editor.language = language_for(target)
        explorer = self.explorer()
        if explorer is not None:
            explorer.explorer_tree.refresh_members(target)
            if new_place:
                explorer.explorer_tree.reload()
        self.notify(_("Saved {name}").format(name=window.display_name), timeout=2)
        return True

    async def save_as(self, window: EditorWindow) -> bool:
        dialog = FileDialog(_("Save File As"), window.path.parent, name=window.path.name, ok_label=_("~S~ave"))
        if await self.run_dialog(dialog) != Command.OK or dialog.chosen is None:
            return False
        target = dialog.chosen
        if target != window.path and target.exists():
            box = MessageBox(_("Save As"), _("{name} exists. Replace it?").format(name=target.name),
                             [(_("~Y~es"), Command.YES, "yes"), (_("~N~o"), Command.NO, "no")])
            if await self.run_dialog(box) != Command.YES:
                return False
        if self.editor_for(target) not in (None, window):
            await self.run_dialog(information(_("Save As"), _("{name} is open in another window").format(
                name=target.name)))
            return False
        return await self.save(window, target)

    async def close_editor(self, window: EditorWindow) -> bool:
        """Close ``window``; with unsaved changes, ask first. False when the user kept it open."""
        if window.dirty:
            self.raise_window(window)
            answer = await self.run_dialog(save_changes(window.display_name))
            if answer == Command.CANCEL:
                return False
            if answer == Command.YES and not await self.save(window):
                return False
        outline = self.outline()
        window.close()
        if outline is not None and outline.source is window:
            rest = [w for w in self.editors() if w is not window]
            outline.load(rest[-1] if rest else None)
        return True

    async def close_window(self, window: Window) -> None:
        if isinstance(window, EditorWindow):
            await self.close_editor(window)
        else:
            window.close()
            self.call_after_refresh(self.layout_windows)

    # ------------------------------------------------------------ search
    async def find(self, window: EditorWindow, ask: bool) -> None:
        editor = window.editor
        if ask or not self.search_text:
            selected = editor.selected_text
            query = selected if selected and "\n" not in selected else self.search_text
            dialog = SearchDialog(query=query, options=self.search_options)
            if await self.run_dialog(dialog) != Command.OK:
                return
            self.search_text, self.search_options = dialog.search_text, dialog.options
        try:
            pattern = compile_pattern(self.search_text, self.search_options)
        except SearchError as exc:
            await self.run_dialog(information(_("Find"), str(exc)))
            return
        document = editor.document
        start, end = sorted(editor.selection)
        backward = self.search_options.backward
        position = document.get_index_from_location(start if backward else end)
        match, wrapped = find_wrapping(editor.text, pattern, position, backward=backward)
        if match is None:
            await self.run_dialog(information(_("Find"), _("Search string not found: {text}").format(
                text=self.search_text)))
            return
        editor.selection = (document.get_location_from_index(match.start()),  # type: ignore[assignment]
                            document.get_location_from_index(match.end()))
        editor.call_after_refresh(editor.reveal_cursor)
        self.raise_window(window)
        editor.focus()
        if wrapped:
            self.notify(_("Search wrapped around"), timeout=2)

    async def goto_line(self, window: EditorWindow) -> None:
        dialog = GotoLineDialog(window.editor.cursor_location[0] + 1)
        if await self.run_dialog(dialog) == Command.OK and dialog.line is not None:
            window.editor.go_to(dialog.line - 1)
            self.raise_window(window)
            window.editor.focus()

    # ------------------------------------------------------------ commands
    async def run_dialog(self, dialog) -> Command:
        """Run ``dialog`` modally and return the command it ended with. Call from a worker."""
        return await self.push_screen_wait(DialogScreen(dialog))

    def dialog_open(self) -> bool:
        return isinstance(self.screen, DialogScreen)

    def action_command(self, name: str) -> None:
        # Priority bindings fire under a dialog too; the dialog owns the keyboard then.
        if not self.dialog_open():
            self.post_message(CommandMessage(COMMANDS[name]))

    def on_command_message(self, message: CommandMessage) -> None:
        message.stop()
        # textual-vision's Program would exit on QUIT by itself: every command goes through run_command.
        message.prevent_default()
        if message.command != Command.VALID:
            self.run_command(message.command, message.info)

    @work(group="command")
    async def run_command(self, command: int, info: object = None) -> None:
        editor = self.active_editor()
        if command == Command.QUIT:
            for window in self.editors():
                if not await self.close_editor(window):
                    return
            self.exit(0)
        elif command == Command.MENU:
            if self.menu_bar is not None and not self.menu_bar.active:
                self.menu_bar.activate()
        elif command == Command.CLOSE:
            window = info if isinstance(info, Window) else self.active_window()
            if window is not None:
                await self.close_window(window)
        elif command == CM_WELCOME:
            self.show_welcome()
        elif command == CM_ABOUT:
            await self.run_dialog(about_box(about_lines(about())))
        elif command == CM_OPEN_FOLDER:
            if isinstance(info, Path):
                await self.open_folder(info)
                return
            dialog = FileDialog(_("Open Folder"), self.folder or Path.cwd(), folders=True)
            if await self.run_dialog(dialog) == Command.OK and dialog.chosen is not None:
                await self.open_folder(dialog.chosen)
        elif command == CM_OPEN_FILE:
            if isinstance(info, Path):
                await self.open_file(info)
                return
            start = editor.path.parent if editor is not None else (self.folder or Path.cwd())
            dialog = FileDialog(_("Open File"), start, pattern="*.py")
            if await self.run_dialog(dialog) == Command.OK and dialog.chosen is not None:
                await self.open_file(dialog.chosen)
        elif command == CM_EXPLORER:
            if self.folder is None:
                self.run_command(CM_OPEN_FOLDER)
            else:
                self.show_explorer()
        elif command == CM_OUTLINE:
            self.show_outline()
        elif command == CM_NEXT:
            self.next_window()
        elif editor is None:
            return  # the rest needs an editor
        elif command == CM_SAVE:
            await self.save(editor)
        elif command == CM_SAVE_AS:
            await self.save_as(editor)
        elif command == CM_SAVE_ALL:
            for window in self.editors():
                if window.dirty and not await self.save(window):
                    return
        elif command == CM_FIND:
            await self.find(editor, ask=True)
        elif command == CM_FIND_AGAIN:
            await self.find(editor, ask=False)
        elif command == CM_GOTO_LINE:
            await self.goto_line(editor)
        elif command == CM_UNDO:
            editor.editor.undo()
        elif command == CM_REDO:
            editor.editor.redo()


def run(path: Path | None = None) -> int:
    """Run the TUI until the user exits; the exit code for the CLI."""
    result = TurbodooApp(path).run()
    return result if isinstance(result, int) else 0
