# SPDX-License-Identifier: GPL-3.0-or-later
# The desktop's base (themes at start-up, CSS, bars, windows' numbers, busy, dialogs, processes) is TurboFrame's
# turboframe.ui.app.DesktopApp; the editors' flows (open, save, save as, close, go to line) its
# turboframe.ui.editing.EditorMixin, and Find, Replace and Search again its turboframe.ui.searching.SearchMixin.
"""The Turbodoo desktop: open a folder of Odoo addons, explore it, edit and save its Python files.

Keys (also shown in the menus and the status line):

=================  =====================================================
F10                the menu bar (Left/Right walk it, Enter or Down open)
Alt+letter         the menu of that letter (Alt+F File, Alt+S Search...)
Ctrl+O, F3         File > Open Folder, Open File
F2, Ctrl+S         File > Save (in the Explorer, F2 renames)
Ctrl+F, Ctrl+R     Search > Find, Replace (in the Explorer, Ctrl+R refreshes)
Ctrl+L             Search > Search again
Shift+F2           Search > Find in files (also Ctrl+Shift+F)
Ctrl+G             Search > Go to line
F12, Ctrl+click    Search > Go to definition (Python; Odoo references in XML, JS, manifests)
Shift+F12          Search > Find references
Ctrl+F1            Search > Symbol information (the server's hover)
Alt+Left           Search > Go back (to where Go to definition or a reference was taken)
Ctrl+F9            Run > Run: debug the program (debugpy) to the next breakpoint
F7, F8, Shift+F8   Run > Trace into, Step over, Step out (F7 / F8 start the program stopped on its first line)
Ctrl+F2            Run > Program reset (end the program being debugged)
Ctrl+F8            Run > Toggle breakpoint (also a click on the line number)
Ctrl+F3            Run > Call stack
Ctrl+Space         Edit > Complete: the name under the cursor (the list also opens by itself as you type);
                   Ctrl+N where the terminal does not pass Ctrl+Space on. On an Odoo shell window (after
                   Ctrl+]): Edit > Insert model or field..., which writes a name at the shell's prompt
F5, F6, Shift+F6   Window > Zoom, Next, Previous; Alt+1..9 the window of that number
Ctrl+B, Alt+L      Window > Explorer, Outline
Alt+F3, Ctrl+W     close the active window (asking about unsaved changes)
F1                 Help > About
Alt+X              exit (asking about unsaved changes and running Odoo shells)
Ctrl+]             in an Odoo shell (Run > Odoo shell): the keyboard back to the desktop; until then every
                   key, Alt+X and F10 included, is the shell's
=================  =====================================================

The desktop has the Explorer at the left, the editors in the middle (Find in
files' results and the debugger's Output below them) and the Outline at the right (while debugging, the
Call stack and Variables over it). Every command goes
through ``run_command``. While a dialog is open it owns the keyboard.
"""

from __future__ import annotations

from pathlib import Path

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.events import DescendantFocus
from textual.geometry import Region
from textual.widgets import Static
from textual_vision.constants import Command, WindowFlag
from textual_vision.events import CommandMessage
from textual_vision.frame import Frame
from textual_vision.menus import Menu, MenuItem, Separator, SubMenu
from textual_vision.status_line import StatusDef, StatusItem
from textual_vision.window import Window
from turboframe import i18n as turboframe_i18n
from turboframe import process as children
from turboframe.ui.app import DesktopApp
from turboframe.ui.desktop import DropMenuBar, HintStatusLine
from turboframe.ui.editing import CM_GOTO_LINE, EDITOR_COMMANDS, EditorMixin
from turboframe.ui.searching import CM_FIND, CM_REPLACE, CM_SEARCH_AGAIN, SEARCH_COMMANDS, SearchMixin
from turboframe.ui.windows import LocationsWindow

from turbodoo.core.about import about_lines
from turbodoo.core.pysymbols import Symbol
from turbodoo.i18n import _
from turbodoo.services import preferences
from turbodoo.services.about import about
from turbodoo.tui import icons as icons_mod
from turbodoo.tui import themes  # noqa: F401 (Turbodoo's token kinds and $turbodoo- roles, registered on import)
from turbodoo.tui.colors import ColorsMixin
from turbodoo.tui.dialogs import FileDialog, about_box, information, shown_path
from turbodoo.tui.editor import EditorWindow
from turbodoo.tui.explorer import ExplorerWindow
from turbodoo.tui.explorer_ops import ExplorerMixin
from turbodoo.tui.findfiles import FindInFilesMixin, FindResultsWindow
from turbodoo.tui.debug import (
    CM_BREAKPOINT,
    CM_CALL_STACK,
    CM_CLEAR_BREAKPOINTS,
    CM_ODOO,
    CM_OUTPUT,
    CM_PAUSE,
    CM_PROGRAM,
    CM_RESET,
    CM_RESTART,
    CM_RUN,
    CM_STEP_INTO,
    CM_STEP_OUT,
    CM_STEP_OVER,
    CM_VARIABLES,
    DEBUG_COMMANDS,
    CallStackWindow,
    DebugMixin,
    VariablesWindow,
)
from turbodoo.services.lsp import PythonSetup
from turbodoo.tui.lsp import (
    CM_LSP_BACK,
    CM_LSP_DEFINITION,
    CM_LSP_HOVER,
    CM_LSP_PROBLEMS,
    CM_LSP_REFERENCES,
    CM_LSP_RESTART,
    CM_LSP_SETUP,
    LSP_COMMANDS,
    LspMixin,
)
from turbodoo.tui.git import GIT_COMMANDS, DiffWindow, GitLogWindow, GitMixin, _GitWindow
from turbodoo.tui.models import CM_MODELS, CM_MODELS_SOURCE, ModelsMixin, ModelsWindow
from turbodoo.tui.oql import OqlEditorMixin
from turbodoo.tui.oql_console import (CM_OQL_CONSOLE, CM_OQL_JOURNAL, OQL_COMMANDS, OqlConsoleMixin,
                                     OqlConsoleWindow)
from turbodoo.tui.outline import REDO_AFTER, OutlineWindow
from turbodoo.tui.rad import CM_ADD_FIELDS, CM_ADD_MODEL, RadMixin
from turbodoo.tui.rad_web import CM_ADD_COMPONENT, CM_ADD_CONTROLLER, RadWebMixin
from turbodoo.tui.scaffold import CM_NEW_MODULE, ScaffoldMixin
from turbodoo.tui.workspace import CM_WORKSPACE, WORKSPACE_COMMANDS, WorkspaceMixin
from turbodoo.tui.connections import CM_CONNECTIONS, CONNECTION_COMMANDS, ConnectionsMixin
from turbodoo.tui.instances import CM_INSPECT, INSTANCE_COMMANDS, InstancesMixin, InstanceWindow
from turbodoo.tui.odoo_shell import (CM_INSTANCE_SHELL, CM_ODOO_SHELL, SHELL_COMMANDS, OdooShellMixin,
                                     OdooShellWindow, console_has_keyboard, console_hint)
from turbodoo.tui.shell_assist import CM_INSERT_NAME, ShellAssistMixin

(CM_ABOUT, CM_WELCOME, CM_OPEN_FOLDER, CM_FIND_IN_FILES, CM_EXPLORER, CM_OUTLINE, CM_RESULTS, CM_SELECT_ALL,
 CM_COLORS, CM_ICONS, CM_COMPLETE) = (Command.USER + n for n in range(1, 12))
# Find, Replace, Search again and Go to line are TurboFrame's (turboframe.ui.searching, turboframe.ui.editing)

# The names key bindings use, and the commands they post.
COMMANDS: dict[str, int] = {
    "QUIT": Command.QUIT, "CLOSE": Command.CLOSE, "ABOUT": CM_ABOUT, "WELCOME": CM_WELCOME,
    "OPEN_FOLDER": CM_OPEN_FOLDER, "OPEN": Command.OPEN, "OPEN_FILE": Command.OPEN, "SAVE": Command.SAVE,
    "FIND": CM_FIND, "REPLACE": CM_REPLACE, "FIND_AGAIN": CM_SEARCH_AGAIN, "FIND_IN_FILES": CM_FIND_IN_FILES,
    "GOTO_LINE": CM_GOTO_LINE, "EXPLORER": CM_EXPLORER, "OUTLINE": CM_OUTLINE, "NEXT": Command.NEXT,
    "PREV": Command.PREV, "ZOOM": Command.ZOOM, "DEFINITION": CM_LSP_DEFINITION, "REFERENCES": CM_LSP_REFERENCES,
    "HOVER": CM_LSP_HOVER, "BACK": CM_LSP_BACK, "RUN": CM_RUN, "STEP_INTO": CM_STEP_INTO, "STEP_OVER": CM_STEP_OVER,
    "STEP_OUT": CM_STEP_OUT, "RESET": CM_RESET, "BREAKPOINT": CM_BREAKPOINT, "CALL_STACK": CM_CALL_STACK,
    "COMPLETE": CM_COMPLETE,
}
EXPLORER_WIDTH, OUTLINE_WIDTH, RESULTS_HEIGHT = ExplorerWindow.WIDTH, 36, 9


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

    HINT = _("Ctrl+O open a folder of addons · F10 menu")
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


class TurbodooApp(ColorsMixin, ExplorerMixin, FindInFilesMixin, GitMixin, OqlConsoleMixin, OqlEditorMixin, LspMixin,
                  DebugMixin, ScaffoldMixin, RadMixin, RadWebMixin, ModelsMixin, WorkspaceMixin, ConnectionsMixin,
                  InstancesMixin, OdooShellMixin, ShellAssistMixin, EditorMixin, SearchMixin, DesktopApp):
    TITLE = "Turbodoo"
    # DesktopApp (TurboFrame) gives the desktop's CSS, Alt+1..9, the themes' start-up from the preferences
    # (colors_store: turbodoo.tui.colors.ColorsMixin), the bars, busy, run_dialog and the processes' lifecycle
    CELL_SCROLLBARS = False  # Textual's own scroll bars, as Turbodoo has always drawn them
    # EditorMixin (TurboFrame): open, save, save as, close and go to line; SearchMixin: Find, Replace, Search again
    EDITOR_WINDOW = EditorWindow

    BINDINGS = [
        # Plain bindings where a focused view has its own use of the key (F2 renames in the Explorer,
        # Ctrl+R refreshes it); priority where the editor would take the key (F5, F6, Ctrl+W).
        Binding("f2,ctrl+s", "command('SAVE')", "Save", show=False),
        Binding("f3", "command('OPEN')", "Open", show=False),
        Binding("ctrl+f", "command('FIND')", "Find", show=False),
        Binding("ctrl+r", "command('REPLACE')", "Replace", show=False),
        Binding("ctrl+l", "command('FIND_AGAIN')", "Search again", show=False),
        Binding("ctrl+g", "command('GOTO_LINE')", "Go to line", show=False),
        # not a priority: the editor completes by itself; an Odoo shell window (its console released by Ctrl+])
        # opens the shell's assistant (docs/architecture/shell-assistant.md)
        Binding("ctrl+space,ctrl+@,ctrl+n", "command('COMPLETE')", "Complete", show=False),
        Binding("shift+f2,ctrl+shift+f", "command('FIND_IN_FILES')", "Find in files", show=False, priority=True),
        Binding("ctrl+o", "command('OPEN_FOLDER')", "Open folder", show=False, priority=True),
        Binding("alt+x,ctrl+q", "command('QUIT')", "Exit", show=False, priority=True),
        Binding("alt+f3,ctrl+w", "command('CLOSE')", "Close", show=False, priority=True),
        Binding("f1", "command('ABOUT')", "About", show=False, priority=True),
        Binding("f5", "command('ZOOM')", "Zoom", show=False, priority=True),
        Binding("f6,ctrl+pagedown", "command('NEXT')", "Next window", show=False, priority=True),
        Binding("shift+f6,ctrl+pageup", "command('PREV')", "Previous window", show=False, priority=True),
        Binding("ctrl+b", "command('EXPLORER')", "Explorer", show=False, priority=True),
        Binding("alt+l,ctrl+shift+o", "command('OUTLINE')", "Outline", show=False, priority=True),
        Binding("f12", "command('DEFINITION')", "Go to definition", show=False, priority=True),
        Binding("shift+f12", "command('REFERENCES')", "Find references", show=False, priority=True),
        Binding("ctrl+f1", "command('HOVER')", "Symbol information", show=False, priority=True),
        Binding("alt+left", "command('BACK')", "Go back", show=False, priority=True),
        Binding("ctrl+f9", "command('RUN')", "Run", show=False, priority=True),
        Binding("f7", "command('STEP_INTO')", "Trace into", show=False, priority=True),
        Binding("f8", "command('STEP_OVER')", "Step over", show=False, priority=True),
        Binding("shift+f8", "command('STEP_OUT')", "Step out", show=False, priority=True),
        Binding("ctrl+f2", "command('RESET')", "Program reset", show=False, priority=True),
        Binding("ctrl+f8", "command('BREAKPOINT')", "Toggle breakpoint", show=False, priority=True),
        Binding("ctrl+f3", "command('CALL_STACK')", "Call stack", show=False, priority=True),
    ]  # Alt+1..9: DesktopApp's

    def __init__(self, path: Path | None = None, *, palette: str | None = None, colors: str | None = None,
                 python: PythonSetup | None = None, workspace: Path | None = None) -> None:
        turboframe_i18n.use("en")  # TurboFrame's texts in Turbodoo's language (English), not the system's
        super().__init__(palette=palette, colors=colors)  # DesktopApp: the palette and depth, or the preferences'
        saved = preferences.load()
        self.icons = saved.get("icons") if saved.get("icons") in icons_mod.MODES else icons_mod.PLAIN
        self.start_path = path
        self.folder: Path | None = None
        self.editor_layout = "stack"  # stack (the default), tile or cascade: Window > Tile, Cascade
        self._outline_timer = None
        self._lsp_init(python)
        self._debug_init()
        self._shell_init()
        self._workspace_init(workspace, python is not None and python != PythonSetup())
        self._connections_init()
        self._oql_init()
        self._oql_console_init()

    # ------------------------------------------------------------ the shell
    def init_menu_bar(self) -> Menu:
        return Menu(items=[
            SubMenu(_("~F~ile"),
                    MenuItem(_("Open ~f~older..."), CM_OPEN_FOLDER, "Ctrl+O"),
                    MenuItem(_("~O~pen file..."), Command.OPEN, "F3"),
                    Separator(),
                    MenuItem(_("New Odoo ~m~odule..."), CM_NEW_MODULE),
                    MenuItem(_("Add mo~d~el to module..."), CM_ADD_MODEL),
                    MenuItem(_("Add f~i~elds to model..."), CM_ADD_FIELDS),
                    MenuItem(_("Add con~t~roller..."), CM_ADD_CONTROLLER),
                    MenuItem(_("Add O~W~L component..."), CM_ADD_COMPONENT),
                    Separator(),
                    MenuItem(_("~S~ave"), Command.SAVE, "F2"),
                    MenuItem(_("Save ~a~s..."), Command.SAVE_AS),
                    MenuItem(_("Save a~l~l"), Command.SAVE_ALL),
                    Separator(),
                    MenuItem(_("E~x~it"), Command.QUIT, "Alt+X")),
            SubMenu(_("~E~dit"),
                    MenuItem(_("~U~ndo"), Command.UNDO, "Ctrl+Z"),
                    MenuItem(_("~R~edo"), Command.REDO, "Ctrl+Y"),
                    Separator(),
                    MenuItem(_("Cu~t~"), Command.CUT, "Ctrl+X"),
                    MenuItem(_("~C~opy"), Command.COPY, "Ctrl+C"),
                    MenuItem(_("~P~aste"), Command.PASTE, "Ctrl+V"),
                    Separator(),
                    MenuItem(_("Select ~a~ll"), CM_SELECT_ALL, "Ctrl+A"),
                    Separator(),
                    MenuItem(_("C~o~mplete"), CM_COMPLETE, "Ctrl+Space"),
                    *([MenuItem(_("Insert ~m~odel or field..."), CM_INSERT_NAME)] if self.console_offered() else [])),
            SubMenu(_("~S~earch"),
                    MenuItem(_("~F~ind..."), CM_FIND, "Ctrl+F"),
                    MenuItem(_("~R~eplace..."), CM_REPLACE, "Ctrl+R"),
                    MenuItem(_("~S~earch again"), CM_SEARCH_AGAIN, "Ctrl+L"),
                    MenuItem(_("Fin~d~ in files..."), CM_FIND_IN_FILES, "Shift+F2"),
                    Separator(),
                    MenuItem(_("~G~o to line number..."), CM_GOTO_LINE, "Ctrl+G"),
                    Separator(),
                    MenuItem(_("Go to d~e~finition"), CM_LSP_DEFINITION, "F12"),
                    MenuItem(_("Find refere~n~ces"), CM_LSP_REFERENCES, "Shift+F12"),
                    MenuItem(_("Symbol ~i~nformation"), CM_LSP_HOVER, "Ctrl+F1"),
                    MenuItem(_("Go ~b~ack"), CM_LSP_BACK, "Alt+Left")),
            SubMenu(_("~R~un"),
                    MenuItem(_("~R~un"), CM_RUN, "Ctrl+F9"),
                    MenuItem(_("~T~race into"), CM_STEP_INTO, "F7"),
                    MenuItem(_("~S~tep over"), CM_STEP_OVER, "F8"),
                    MenuItem(_("Step o~u~t"), CM_STEP_OUT, "Shift+F8"),
                    MenuItem(_("~P~ause"), CM_PAUSE),
                    MenuItem(_("Program res~e~t"), CM_RESET, "Ctrl+F2"),
                    MenuItem(_("Rest~a~rt"), CM_RESTART),
                    Separator(),
                    MenuItem(_("Toggle ~b~reakpoint"), CM_BREAKPOINT, "Ctrl+F8"),
                    MenuItem(_("~C~lear all breakpoints"), CM_CLEAR_BREAKPOINTS),
                    Separator(),
                    MenuItem(_("Program and ar~g~uments..."), CM_PROGRAM),
                    MenuItem(_("~O~doo server..."), CM_ODOO),
                    *([MenuItem(_("Odoo s~h~ell..."), CM_ODOO_SHELL)] if self.console_offered() else []),
                    Separator(),
                    MenuItem(_("Call stac~k~"), CM_CALL_STACK, "Ctrl+F3"),
                    MenuItem(_("~V~ariables"), CM_VARIABLES),
                    MenuItem(_("Output"), CM_OUTPUT)),
            SubMenu(_("~G~it"), *self.git_menu_items()),  # TurboFrame's, narrowed by GIT_FEATURES
            SubMenu(_("~I~nstances"),
                    MenuItem(_("~W~orkspace..."), CM_WORKSPACE),
                    MenuItem(_("~M~anage connections..."), CM_CONNECTIONS),
                    Separator(),
                    MenuItem(_("~I~nspect instance..."), CM_INSPECT),
                    MenuItem(_("~O~QL console..."), CM_OQL_CONSOLE),
                    MenuItem(_("OQL ~j~ournal..."), CM_OQL_JOURNAL),
                    *([MenuItem(_("Odoo ~s~hell..."), CM_INSTANCE_SHELL)] if self.console_offered() else [])),
            SubMenu(_("~W~indow"),
                    MenuItem(_("~E~xplorer"), CM_EXPLORER, "Ctrl+B"),
                    MenuItem(_("~O~utline"), CM_OUTLINE, "Alt+L"),
                    MenuItem(_("Find ~r~esults"), CM_RESULTS),
                    MenuItem(_("~P~roblems"), CM_LSP_PROBLEMS),
                    MenuItem(_("Odoo ~m~odels"), CM_MODELS),
                    MenuItem(_("Odoo models ~s~ource..."), CM_MODELS_SOURCE, "Ctrl+E"),
                    Separator(),
                    MenuItem(_("~T~ile"), Command.TILE),
                    MenuItem(_("C~a~scade"), Command.CASCADE),
                    Separator(),
                    MenuItem(_("~Z~oom"), Command.ZOOM, "F5"),
                    MenuItem(_("~N~ext"), Command.NEXT, "F6"),
                    MenuItem(_("Pre~v~ious"), Command.PREV, "Shift+F6"),
                    MenuItem(_("~C~lose"), Command.CLOSE, "Alt+F3"),
                    MenuItem(_("Close a~l~l"), Command.CLOSE_ALL),
                    MenuItem(_("~W~elcome"), CM_WELCOME)),
            SubMenu(_("~O~ptions"),
                    MenuItem(_("~C~olors..."), CM_COLORS),
                    Separator(),
                    MenuItem(_("Python and ~O~doo..."), CM_LSP_SETUP),
                    MenuItem(_("~R~estart the Python server"), CM_LSP_RESTART),
                    Separator(),
                    MenuItem(_("Plain ~s~ymbols"), CM_ICONS, param=icons_mod.PLAIN),
                    MenuItem(_("~F~ile type marks"), CM_ICONS, param=icons_mod.MARKS)),
            SubMenu(_("~H~elp"),
                    MenuItem(_("~A~bout..."), CM_ABOUT, "F1")),
        ])

    def init_status_line(self) -> list[StatusDef]:
        return [StatusDef(0, 0xFFFF, [
            StatusItem(_("~F2~ Save"), "", Command.SAVE),
            StatusItem(_("~F3~ Open"), "", Command.OPEN),
            StatusItem(_("~Ctrl+F~ Find"), "", CM_FIND),
            StatusItem(_("~F5~ Zoom"), "", Command.ZOOM),
            StatusItem(_("~F6~ Next"), "", Command.NEXT),
            StatusItem(_("~F10~ Menu"), "f10", Command.MENU),
            StatusItem(_("~Alt+X~ Exit"), "", Command.QUIT),
        ])]

    def on_mount(self) -> None:
        # processes may start (again: another app may have closed on this loop) before the folder opens; then
        # DesktopApp's on_mount, and its on_unmount when Turbodoo closes: nothing it started outlives it
        children.opening()
        if self.start_path is None:
            self.load_workspace()  # the global settings (and --workspace's)
            self.show_welcome()
        else:
            self.run_command(CM_OPEN_FOLDER, self.start_path)
        self.call_after_refresh(self.update_status)

    def on_resize(self) -> None:
        self.call_after_refresh(self.layout_windows)

    def update_status(self) -> None:
        status = self.status_line
        if not isinstance(status, HintStatusLine):
            return
        active = self.active_window()
        if isinstance(active, OdooShellWindow):
            status.set_hint(console_hint())
        elif isinstance(active, ExplorerWindow):
            status.set_hint(active.explorer_tree.hint())
        elif isinstance(active, OutlineWindow):
            status.set_hint(OutlineWindow.HINT)
        elif isinstance(active, (LocationsWindow, CallStackWindow, VariablesWindow)) and getattr(active, "HINT", None):
            status.set_hint(self.debug_hint() or active.HINT)
        elif isinstance(active, (_GitWindow, DiffWindow)):
            status.set_hint(active.hint())  # what GIT_FEATURES offers, not the class's whole list
        elif isinstance(active, (ModelsWindow, InstanceWindow, OqlConsoleWindow)):
            status.set_hint(type(active).HINT)
        elif isinstance(active, WelcomeWindow):
            status.set_hint(WelcomeWindow.HINT)
        elif isinstance(active, EditorWindow):
            language = active.editor.language or _("text")
            branch = f" · git {self.git_state.branch or '?'}" if self.git_state is not None else ""
            problem = active.editor.diagnostic_at(*active.editor.cursor_location) if active.editor.diagnostics else None
            if self.debug_hint():
                status.set_hint(self.debug_hint())
            elif problem is not None:
                status.set_hint(f"{problem.severity}: {' '.join(problem.message.split())}")
            else:
                status.set_hint(f"{language} · {shown_path(active.path)}{branch}")
        else:
            status.set_hint(shown_path(self.folder) if self.folder is not None else _("No folder open: Ctrl+O"))

    # ------------------------------------------------------------ windows
    def windows(self) -> list[Window]:
        """The desktop's windows, in the order they were mounted (DesktopApp's are bottom to top)."""
        return list(self.desktop.query(Window)) if self.desktop is not None else []

    def explorer(self) -> ExplorerWindow | None:
        return next((w for w in self.windows() if isinstance(w, ExplorerWindow)), None)

    explorer_window = explorer  # the name TurboFrame's editor flows look for (a save refreshes its members)

    def outline(self) -> OutlineWindow | None:
        return next((w for w in self.windows() if isinstance(w, OutlineWindow)), None)

    def find_results_window(self) -> FindResultsWindow | None:
        return next((w for w in self.windows() if isinstance(w, FindResultsWindow)), None)

    def active_window(self) -> Window | None:
        current = self.desktop.current if self.desktop is not None else None
        return current if isinstance(current, Window) else None

    def active_editor(self) -> EditorWindow | None:
        """The active editor; with the Outline active, the editor it shows."""
        window = self.active_window()
        if isinstance(window, EditorWindow):
            return window
        outline = self.outline()
        if outline is not None and outline.source in self.editors():
            return outline.source
        editors = self.editors()
        return editors[-1] if editors else None

    def open_text(self, path: Path) -> str | None:
        """The text of ``path`` in its editor, unsaved changes included (the Explorer's symbols)."""
        window = self.editor_for(path)
        return window.editor.text if window is not None else None

    def raise_window(self, window: Window) -> None:
        self.desktop.current = window
        self.call_after_refresh(self._sync_frames)
        self.set_timer(0.1, self._sync_frames)  # a window mounted in the same moment draws its frame later

    def _sync_frames(self) -> None:
        """Only the active window has the double frame and its scroll bars; the Outline shows its editor."""
        current = self.active_window()
        for window in self.windows():
            # not window.frame (query_one): a window being closed loses its frame before it leaves the desktop
            frame = next(iter(window.query_children(Frame)), None) if window.is_mounted else None
            if frame is not None:
                frame.active = window is current
        outline = self.outline()
        if isinstance(current, EditorWindow) and outline is not None and outline.source is not current:
            self._stop_outline_timer()
            outline.load(current)
        self.update_status()

    def regions(self) -> dict[str, Region]:
        """Where the Explorer, the editors, the Outline and Find in files' results go on the desktop."""
        width = self.desktop.size.width or self.size.width or 100
        height = self.desktop.size.height or max(self.size.height - 2, 10)
        explorer = EXPLORER_WIDTH if self.explorer() is not None and width >= 70 else 0
        side = self.outline() is not None or bool(self.debug_windows())
        outline = OUTLINE_WIDTH if side and width - explorer >= 70 else 0
        middle = max(20, width - explorer - outline)
        bottom = any(isinstance(w, LocationsWindow) for w in self.windows()) or self.git_log() is not None
        results = RESULTS_HEIGHT if bottom and height >= 20 else 0
        return {"explorer": Region(0, 0, explorer or EXPLORER_WIDTH, height),
                "editor": Region(explorer, 0, middle, height - results),
                "results": Region(explorer, height - (results or RESULTS_HEIGHT), middle, results or RESULTS_HEIGHT),
                "outline": Region(width - (outline or OUTLINE_WIDTH), 0, outline or OUTLINE_WIDTH, height),
                # the debugger's: Call stack over Variables, where the Outline is
                "stack": Region(width - (outline or OUTLINE_WIDTH), 0, outline or OUTLINE_WIDTH, max(5, height // 3)),
                "variables": Region(width - (outline or OUTLINE_WIDTH), max(5, height // 3), outline or OUTLINE_WIDTH,
                                    height - max(5, height // 3))}

    @staticmethod
    def _place(window: Window, region: Region) -> None:
        if window.zoomed:
            return
        window.styles.offset = (region.x, region.y)
        window.styles.width = region.width
        window.styles.height = region.height

    def layout_windows(self) -> None:
        if self.desktop is None:
            return
        regions = self.regions()
        for window in self.windows():
            if isinstance(window, ExplorerWindow):
                self._place(window, regions["explorer"])
            elif isinstance(window, OutlineWindow):
                self._place(window, regions["outline"])
            elif isinstance(window, CallStackWindow):
                self._place(window, regions["stack"])
            elif isinstance(window, VariablesWindow):
                self._place(window, regions["variables"])
            elif isinstance(window, (LocationsWindow, GitLogWindow)):
                self._place(window, regions["results"])
            elif isinstance(window, (EditorWindow, _GitWindow, DiffWindow, ModelsWindow, InstanceWindow,
                                     OdooShellWindow)) and self.editor_layout == "stack":
                self._place(window, regions["editor"])
        if self.editor_layout == "tile":
            self.desktop.tile(regions["editor"])
        elif self.editor_layout == "cascade":
            self.desktop.cascade(regions["editor"])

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
            window = ExplorerWindow(self.folder, icons=self.icons, number=self.free_number())
            self.insert_window(window)
            self.layout_windows()
        self.raise_window(window)
        self.call_after_refresh(window.explorer_tree.focus)

    def show_outline(self, focus: bool = True) -> OutlineWindow:
        window = self.outline()
        if window is None:
            window = OutlineWindow(number=self.free_number())
            current = self.active_window()
            self.insert_window(window)
            self.layout_windows()
            window.load(self.active_editor())
            if not focus and current is not None:
                self.raise_window(current)
        if focus:
            self.raise_window(window)
        return window

    def insert_in_editor_area(self, window: Window) -> Window:
        """A window where the editors are (Git's windows, a diff)."""
        self.insert_window(window)
        self.layout_windows()
        self.raise_window(window)
        return window

    def open_results_window(self, window: Window) -> Window:
        """Find in files' results along the bottom of the editors' place."""
        from textual_vision.constants import OptionFlag

        window.tv_options &= ~OptionFlag.TILEABLE
        self.insert_window(window)
        self.layout_windows()
        return window

    def on_descendant_focus(self, event: DescendantFocus) -> None:
        """A window became active: the frames, the status line and the Outline follow."""
        self._sync_frames()

    # ------------------------------------------------------------ the editor's events
    def editor_changed(self, window: EditorWindow) -> None:
        """Typing: the Outline, the Explorer's symbols and Git's gutter marks are redone once the keys stop."""
        super().editor_changed(window)  # GitMixin: the gutter marks again; LspMixin: the server hears of it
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
        super().cursor_moved(window)  # LspMixin: the problem under the cursor, if any, on the status line
        outline = self.outline()
        if outline is not None and outline.source is window and outline.text == window.editor.text:
            outline.follow_cursor(window.editor.cursor_location[0])

    def go_to_symbol(self, window: EditorWindow, symbol: Symbol) -> None:
        self.raise_window(window)
        window.editor.go_to(symbol.row, symbol.column, len(symbol.name))
        window.editor.focus()

    @work(group="open")
    async def open_at(self, path: Path, symbol: Symbol) -> None:
        window = await self.open_file(path)
        if window is not None:
            self.go_to_symbol(window, symbol)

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
            await self.lsp_stop()  # the server knows one folder
            for window in self.windows():
                if isinstance(window, (ExplorerWindow, WelcomeWindow, LocationsWindow, _GitWindow, DiffWindow,
                                       GitLogWindow, ModelsWindow)):
                    window.close()
            self.folder = folder
            self.sub_title = shown_path(folder)
            self.load_workspace()  # the workspace at or above it, and its Python setup
            self.insert_window(ExplorerWindow(folder, icons=self.icons, number=self.free_number()))
            self.show_outline(focus=False)
            self.call_after_refresh(self.layout_windows)
            self.start_git_watch()
        if first is not None:
            await self.open_file(first)
        else:
            self.show_explorer()
        return True

    # ------------------------------------------------------------ the editors' hooks (EditorMixin)
    def place_editor(self, window: EditorWindow) -> None:
        self.insert_window(window)
        self.layout_windows()

    def after_open(self, window: EditorWindow) -> None:
        super().after_open(window)  # LspMixin: the language server learns of it (and starts with the first one)
        self.refresh_debug_marks()  # its breakpoints (and the debugger's bar, when it stopped there)
        outline = self.outline()
        if outline is not None:
            outline.load(window)

    def after_close(self, window: EditorWindow) -> None:
        super().after_close(window)  # LspMixin: the server forgets it
        outline = self.outline()
        if outline is not None and outline.source is window:
            rest = [w for w in self.editors() if w is not window]
            outline.load(rest[-1] if rest else None)
        self.call_after_refresh(self.layout_windows)

    async def close_window(self, window: Window, *, ask: bool = True) -> bool:
        """Close ``window``: an editor asks about unsaved changes, an Odoo shell still running asks first (unless
        ``ask`` is False: Close all asked once for all of them)."""
        if ask and isinstance(window, OdooShellWindow) and not await self.confirm_end_shells([window]):
            return False
        closed = await super().close_window(window)
        if closed:
            self.call_after_refresh(self.layout_windows)
        return closed

    # ------------------------------------------------------------ commands
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # A console that has the keyboard gets every key: Turbodoo's shortcuts (priority ones included, which
        # Textual runs before the focused widget sees the key) are refused until Ctrl+] gives the keyboard back.
        if action == "command" and console_has_keyboard(self.focused):
            return False
        return super().check_action(action, parameters)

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
        window = self.active_window()
        editor = self.active_editor()
        explorer = self.explorer()
        if command in (Command.CUT, Command.COPY, Command.PASTE) and isinstance(window, ExplorerWindow):
            # Edit > Cut / Copy / Paste on the Explorer: its files and folders
            self.tree_action(window.explorer_tree,
                             {Command.CUT: "cut", Command.COPY: "copy", Command.PASTE: "paste"}[command])
            return
        if command == Command.QUIT:
            if not await self.confirm_end_shells(self.shell_windows()) or not await self.close_all():
                return
            self.exiting = True  # nothing starts a server again (a document change on its way)
            await self.lsp_shutdown()
            await self.debug_quit()
            self.exit(0)
        elif command == Command.MENU:
            if isinstance(self.menu_bar, DropMenuBar):
                self.menu_bar.open_first()
        elif command == Command.CLOSE_ALL:
            if not await self.confirm_end_shells(self.shell_windows()):  # one question for all of them
                return
            for each in list(self.windows()):
                if not await self.close_window(each, ask=False):
                    return
        elif command == CM_WELCOME:
            self.show_welcome()
        elif command == CM_ABOUT:
            await self.run_dialog(about_box(about_lines(about())))
        elif command == CM_COLORS:
            await self.choose_colors()
        elif command == CM_ICONS:
            self.icons = info if info in icons_mod.MODES else icons_mod.PLAIN
            preferences.set_value("icons", self.icons)
            if explorer is not None:
                explorer.explorer_tree.set_icons(self.icons)
        elif command == CM_OPEN_FOLDER:
            if isinstance(info, Path):
                await self.open_folder(info)
                return
            dialog = FileDialog(_("Open Folder"), self.folder or Path.cwd(), folders=True)
            if await self.run_dialog(dialog) == Command.OK and dialog.chosen is not None:
                await self.open_folder(dialog.chosen)
        elif command == Command.OPEN:
            if isinstance(info, Path):
                await self.open_file(info)
                return
            start = editor.path.parent if editor is not None else (self.folder or Path.cwd())
            dialog = FileDialog(_("Open File"), start)
            if await self.run_dialog(dialog) == Command.OK and dialog.chosen is not None:
                if self.folder is None:
                    await self.open_folder(dialog.chosen)
                else:
                    await self.open_file(dialog.chosen)
        elif command == CM_EXPLORER:
            if self.folder is None:
                self.run_command(CM_OPEN_FOLDER)
            else:
                self.show_explorer()
        elif command == CM_OUTLINE:
            self.show_outline()
            self.call_after_refresh(self.outline().outline_tree.focus)
        elif command == CM_RESULTS:
            results = self.find_results_window()
            if results is not None:
                self.raise_window(results)
                self.call_after_refresh(results.list.focus)
        elif command == CM_FIND_IN_FILES:
            await self.find_in_files()
        elif command == CM_NEW_MODULE:
            await self.new_module()
        elif command == CM_ADD_MODEL:
            await self.add_model(info if isinstance(info, Path) else None)
        elif command == CM_ADD_FIELDS:
            await self.add_fields(info if isinstance(info, Path) else None)
        elif command == CM_ADD_CONTROLLER:
            await self.add_controller(info if isinstance(info, Path) else None)
        elif command == CM_ADD_COMPONENT:
            await self.add_component(info if isinstance(info, Path) else None)
        elif command == CM_MODELS:
            self.show_models()
        elif command == CM_MODELS_SOURCE:
            await self.choose_models_source()
        elif command in WORKSPACE_COMMANDS:
            await self.workspace_command(command, info)
        elif command in CONNECTION_COMMANDS:
            await self.connections_command(command, info)
        elif command in INSTANCE_COMMANDS:
            await self.instances_command(command, info)
        elif command in GIT_COMMANDS:
            await self.git_command(command)
        elif command in LSP_COMMANDS:
            await self.lsp_command(command, info)
        elif command in OQL_COMMANDS:
            await self.oql_command(command, info)
        elif command == CM_RUN and self.oql_runs(window):
            await self.oql_run(window)  # Run > Run on OQL: a console, or a .oql window (docs/architecture/oql.md)
        elif command in DEBUG_COMMANDS:
            await self.debug_command(command, info)
        elif command in SHELL_COMMANDS:
            await self.shell_command(command, info)
        elif command == CM_INSERT_NAME or (command == CM_COMPLETE and isinstance(window, OdooShellWindow)):
            # the shell's assistant (docs/architecture/shell-assistant.md): on an Odoo shell window only
            if isinstance(window, OdooShellWindow):
                await self.insert_in_shell(window)
            else:
                await self.run_dialog(information(_("Insert model or field"), _(
                    "Models and fields are written into an Odoo shell: open one (Run > Odoo shell or Instances > "
                    "Odoo shell), then Ctrl+] and Ctrl+Space in its window.")))
        elif command == Command.NEXT:
            self.cycle_windows(forward=True)
        elif command == Command.PREV:
            self.cycle_windows(forward=False)
        elif command == Command.ZOOM:
            if window is not None:
                window.toggle_zoom()
        elif command in (Command.TILE, Command.CASCADE):
            self.editor_layout = "tile" if command == Command.TILE else "cascade"
            self.layout_windows()
        elif command in EDITOR_COMMANDS:  # Close, Save, Save as, Save all, Go to line (TurboFrame's)
            await self.editor_command(command, info)
        elif command in SEARCH_COMMANDS:  # Find, Replace, Search again (TurboFrame's)
            await self.search_command(command)
        elif editor is None:
            return  # the rest needs an editor
        elif command == Command.UNDO:
            editor.editor.action_undo()
        elif command == Command.REDO:
            editor.editor.action_redo()
        elif command == Command.CUT:
            editor.editor.action_cut()
        elif command == Command.COPY:
            editor.editor.action_copy()
        elif command == Command.PASTE:
            editor.editor.action_paste()
        elif command == CM_SELECT_ALL:
            editor.editor.select_all()
        elif command == CM_COMPLETE:
            editor.editor.focus()
            editor.editor.action_complete()


def run(path: Path | None = None, *, palette: str | None = None, colors: str | None = None,
        python: PythonSetup | None = None, workspace: Path | None = None) -> int:
    """Run the TUI until the user exits; the exit code for the CLI."""
    result = TurbodooApp(path, palette=palette, colors=colors, python=python, workspace=workspace).run()
    return result if isinstance(result, int) else 0
