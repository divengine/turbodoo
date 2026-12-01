# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/app.py (parts: the theme and colour depth at start-up, watch_theme,
# the desktop and menu CSS, get_default_screen, compose with DropMenuBar and HintStatusLine, busy, _cycle,
# _free_number, action_window, _initial_query, search_dialog, search, _replace, _select_in),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: Turbodoo's desktop (Explorer, editors, Outline, results), commands, safety prompts and atomic saves;
# the Python debugger of turbodoo.tui.debug; File > New Odoo module (turbodoo.tui.scaffold); Add model and Add
# fields (turbodoo.tui.rad); Add controller and Add OWL component (turbodoo.tui.rad_web); Window > Odoo models
# (turbodoo.tui.models); the Instances menu (turbodoo.tui.workspace, turbodoo.tui.connections,
# turbodoo.tui.instances); no Div, PHP, web or MCP features.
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
                   Ctrl+N where the terminal does not pass Ctrl+Space on
F5, F6, Shift+F6   Window > Zoom, Next, Previous; Alt+1..9 the window of that number
Ctrl+B, Alt+L      Window > Explorer, Outline
Alt+F3, Ctrl+W     close the active window (asking about unsaved changes)
F1                 Help > About
Alt+X              exit (asking about unsaved changes)
=================  =====================================================

The desktop has the Explorer at the left, the editors in the middle (Find in
files' results and the debugger's Output below them) and the Outline at the right (while debugging, the
Call stack and Variables over it). Every command goes
through ``run_command``. While a dialog is open it owns the keyboard.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path

from textual import constants as textual_constants
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets.text_area import Selection
from textual.events import DescendantFocus
from textual.geometry import Region
from textual.widgets import DirectoryTree, Static
from textual_vision.app import Application
from textual_vision.constants import Command, WindowFlag
from textual_vision.events import CommandMessage
from textual_vision.frame import Frame
from textual_vision.menus import Menu, MenuBar, MenuItem, Separator, SubMenu
from textual_vision.status_line import StatusDef, StatusItem, StatusLine
from textual_vision.window import Window
from turboframe import i18n as turboframe_i18n
from turboframe import process as children
from turboframe.ui.compat import fix_alt_keys
from turboframe.ui.desktop import DropMenuBar, HintStatusLine
from turboframe.ui.windows import LocationsWindow

from turbodoo.core.about import about_lines
from turbodoo.core.pysymbols import Symbol
from turbodoo.core.search import SearchError, compile_pattern, expand, find, find_wrapping, replace_all
from turbodoo.core.search import SearchOptions
from turbodoo.i18n import _
from turbodoo.services import preferences
from turbodoo.services.about import about
from turbodoo.services.files import ChangedOnDisk, FileProblem, read_source, write_source
from turbodoo.tui import icons as icons_mod
from turbodoo.tui import themes
from turbodoo.tui.colors import ColorsMixin
from turbodoo.tui.dialogs import (
    CM_CHANGE_ALL,
    DialogScreen,
    FileDialog,
    GotoLineDialog,
    MessageBox,
    SearchDialog,
    about_box,
    information,
    overwrite_changed,
    replace_prompt,
    save_changes,
    shown_path,
)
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
from turbodoo.tui.git import (
    CM_GIT_CHANGES,
    CM_GIT_COMMIT,
    CM_GIT_DIFF_FILE,
    CM_GIT_FILE_HISTORY,
    CM_GIT_HISTORY,
    GIT_COMMANDS,
    DiffWindow,
    GitLogWindow,
    GitMixin,
    _GitWindow,
)
from turbodoo.tui.models import CM_MODELS, ModelsMixin, ModelsWindow
from turbodoo.tui.outline import REDO_AFTER, OutlineWindow
from turbodoo.tui.rad import CM_ADD_FIELDS, CM_ADD_MODEL, RadMixin
from turbodoo.tui.rad_web import CM_ADD_COMPONENT, CM_ADD_CONTROLLER, RadWebMixin
from turbodoo.tui.scaffold import CM_NEW_MODULE, ScaffoldMixin
from turbodoo.tui.shadow import ShadowScreen
from turbodoo.tui.workspace import CM_WORKSPACE, WORKSPACE_COMMANDS, WorkspaceMixin
from turbodoo.tui.connections import CM_CONNECTIONS, CONNECTION_COMMANDS, ConnectionsMixin
from turbodoo.tui.instances import CM_INSPECT, INSTANCE_COMMANDS, InstancesMixin, InstanceWindow

(CM_ABOUT, CM_WELCOME, CM_OPEN_FOLDER, CM_FIND, CM_REPLACE, CM_FIND_AGAIN, CM_FIND_IN_FILES, CM_GOTO_LINE,
 CM_EXPLORER, CM_OUTLINE, CM_RESULTS, CM_SELECT_ALL, CM_COLORS, CM_ICONS, CM_COMPLETE) = (Command.USER + n
                                                                              for n in range(1, 16))

# The names key bindings use, and the commands they post.
COMMANDS: dict[str, int] = {
    "QUIT": Command.QUIT, "CLOSE": Command.CLOSE, "ABOUT": CM_ABOUT, "WELCOME": CM_WELCOME,
    "OPEN_FOLDER": CM_OPEN_FOLDER, "OPEN": Command.OPEN, "OPEN_FILE": Command.OPEN, "SAVE": Command.SAVE,
    "FIND": CM_FIND, "REPLACE": CM_REPLACE, "FIND_AGAIN": CM_FIND_AGAIN, "FIND_IN_FILES": CM_FIND_IN_FILES,
    "GOTO_LINE": CM_GOTO_LINE, "EXPLORER": CM_EXPLORER, "OUTLINE": CM_OUTLINE, "NEXT": Command.NEXT,
    "PREV": Command.PREV, "ZOOM": Command.ZOOM, "DEFINITION": CM_LSP_DEFINITION, "REFERENCES": CM_LSP_REFERENCES,
    "HOVER": CM_LSP_HOVER, "BACK": CM_LSP_BACK, "RUN": CM_RUN, "STEP_INTO": CM_STEP_INTO, "STEP_OVER": CM_STEP_OVER,
    "STEP_OUT": CM_STEP_OUT, "RESET": CM_RESET, "BREAKPOINT": CM_BREAKPOINT, "CALL_STACK": CM_CALL_STACK,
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


class TurbodooApp(ColorsMixin, ExplorerMixin, FindInFilesMixin, GitMixin, LspMixin, DebugMixin, ScaffoldMixin,
                  RadMixin, RadWebMixin, ModelsMixin, WorkspaceMixin, ConnectionsMixin, InstancesMixin, Application):
    TITLE = "Turbodoo"
    ENABLE_COMMAND_PALETTE = False  # Textual's own palette (Ctrl+P) is not Turbo Vision's
    CSS = """
    MenuBox .menubox--hotkey { color: $menu-hotkey; }
    /* the item under the bar: the menus' own text, but on a monochrome theme dark on the bright bar */
    MenuBar .menubar--item-active, MenuBox .menubox--item-active { color: $turbodoo-menu-active; }
    MenuBar .menubar--hotkey, MenuBox .menubox--hotkey, Button .button--hotkey, Button .button--hotkey-focused {
        text-style: $turbodoo-hotkey-style;  /* none, but underlined on a monochrome theme */
    }
    /* Turbo Vision's desktop: the pattern on its colour */
    Background { background: $turbodoo-desktop; color: $turbodoo-desktop-pattern; }
    """

    BINDINGS = [
        # Plain bindings where a focused view has its own use of the key (F2 renames in the Explorer,
        # Ctrl+R refreshes it); priority where the editor would take the key (F5, F6, Ctrl+W).
        Binding("f2,ctrl+s", "command('SAVE')", "Save", show=False),
        Binding("f3", "command('OPEN')", "Open", show=False),
        Binding("ctrl+f", "command('FIND')", "Find", show=False),
        Binding("ctrl+r", "command('REPLACE')", "Replace", show=False),
        Binding("ctrl+l", "command('FIND_AGAIN')", "Search again", show=False),
        Binding("ctrl+g", "command('GOTO_LINE')", "Go to line", show=False),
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
    ] + [Binding(f"alt+{n}", f"window({n})", show=False) for n in range(1, 10)]

    def __init__(self, path: Path | None = None, *, palette: str | None = None, colors: str | None = None,
                 python: PythonSetup | None = None, workspace: Path | None = None) -> None:
        fix_alt_keys()  # the TUI's own terminal compatibility (turboframe.ui.compat)
        turboframe_i18n.use("en")  # TurboFrame's texts in Turbodoo's language (English), not the system's
        saved = preferences.load()
        palette = palette or saved.get("palette")
        palette = palette if palette in themes.THEMES else themes.DEFAULT
        depth = colors or saved.get("colors", "auto")
        # Rich (and so Textual) sends the colours as deep as the terminal says it can, or as asked
        textual_constants.COLOR_SYSTEM = themes.DEPTHS.get(depth, "auto")
        themes.use(palette)
        super().__init__(theme=themes.DEFAULT)  # textual-vision knows only its own themes
        themes.set_ansi16(self.console.color_system in ("standard", "windows"))
        for p in themes.THEMES.values():
            self.register_theme(p.textual_theme())  # textual-vision's, with Turbodoo's roles
        self.theme = palette
        self.icons = saved.get("icons") if saved.get("icons") in icons_mod.MODES else icons_mod.PLAIN
        self.start_path = path
        self.folder: Path | None = None
        self.search_text = ""
        self.search_replacement = ""
        self.search_options = SearchOptions()
        self.last_search = "find"
        self.editor_layout = "stack"  # stack (the default), tile or cascade: Window > Tile, Cascade
        self._outline_timer = None
        self._lsp_init(python)
        self._debug_init()
        self._workspace_init(workspace, python is not None and python != PythonSetup())
        self._connections_init()

    # ------------------------------------------------------------ the shell
    def watch_theme(self, name: str) -> None:
        """Options > Colors: the CSS follows by itself; what the code paints is painted again."""
        themes.use(name)
        for screen in self.screen_stack:
            for widget in screen.walk_children():
                widget.refresh()

    def get_default_screen(self) -> ShadowScreen:
        return ShadowScreen(id="_default")

    def compose(self):
        for widget in super().compose():
            if isinstance(widget, StatusLine) and not isinstance(widget, HintStatusLine):
                widget = HintStatusLine(defs=self.init_status_line())
                self._status_line = widget
            elif isinstance(widget, MenuBar) and not isinstance(widget, DropMenuBar):
                widget = DropMenuBar(menu=widget.menu)
                self._menu_bar = widget
            yield widget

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
                    MenuItem(_("C~o~mplete"), CM_COMPLETE, "Ctrl+Space")),
            SubMenu(_("~S~earch"),
                    MenuItem(_("~F~ind..."), CM_FIND, "Ctrl+F"),
                    MenuItem(_("~R~eplace..."), CM_REPLACE, "Ctrl+R"),
                    MenuItem(_("~S~earch again"), CM_FIND_AGAIN, "Ctrl+L"),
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
                    Separator(),
                    MenuItem(_("Call stac~k~"), CM_CALL_STACK, "Ctrl+F3"),
                    MenuItem(_("~V~ariables"), CM_VARIABLES),
                    MenuItem(_("Output"), CM_OUTPUT)),
            SubMenu(_("~G~it"),
                    MenuItem(_("~C~hanges"), CM_GIT_CHANGES),
                    MenuItem(_("C~o~mmit..."), CM_GIT_COMMIT),
                    MenuItem(_("~H~istory"), CM_GIT_HISTORY),
                    Separator(),
                    MenuItem(_("~D~iff of the file"), CM_GIT_DIFF_FILE),
                    MenuItem(_("File h~i~story"), CM_GIT_FILE_HISTORY)),
            SubMenu(_("~I~nstances"),
                    MenuItem(_("~W~orkspace..."), CM_WORKSPACE),
                    MenuItem(_("~M~anage connections..."), CM_CONNECTIONS),
                    Separator(),
                    MenuItem(_("~I~nspect instance..."), CM_INSPECT)),
            SubMenu(_("~W~indow"),
                    MenuItem(_("~E~xplorer"), CM_EXPLORER, "Ctrl+B"),
                    MenuItem(_("~O~utline"), CM_OUTLINE, "Alt+L"),
                    MenuItem(_("Find ~r~esults"), CM_RESULTS),
                    MenuItem(_("~P~roblems"), CM_LSP_PROBLEMS),
                    MenuItem(_("Odoo ~m~odels"), CM_MODELS),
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
        children.opening()  # processes may start (again: another app may have closed on this loop)
        if self.start_path is None:
            self.load_workspace()  # the global settings (and --workspace's)
            self.show_welcome()
        else:
            self.run_command(CM_OPEN_FOLDER, self.start_path)
        self.call_after_refresh(self.update_status)

    async def on_unmount(self) -> None:
        """Nothing new starts while Turbodoo closes, what is being started finishes starting (the loop cannot
        close while asyncio starts a process: CPython gh-103847), and nothing it started outlives it."""
        children.closing()
        await children.settle()
        children.kill_all()

    def on_resize(self) -> None:
        self.call_after_refresh(self.layout_windows)

    @contextmanager
    def busy(self, label: str):
        """A spinner and ``label`` in the status line while the block runs."""
        status = self.status_line
        token = status.start_busy(label) if isinstance(status, HintStatusLine) else None
        try:
            yield
        finally:
            if token is not None and isinstance(status, HintStatusLine):
                status.stop_busy(token)

    def update_status(self) -> None:
        status = self.status_line
        if not isinstance(status, HintStatusLine):
            return
        active = self.active_window()
        if isinstance(active, ExplorerWindow):
            status.set_hint(active.explorer_tree.hint())
        elif isinstance(active, OutlineWindow):
            status.set_hint(OutlineWindow.HINT)
        elif isinstance(active, (LocationsWindow, CallStackWindow, VariablesWindow)) and getattr(active, "HINT", None):
            status.set_hint(self.debug_hint() or type(active).HINT)
        elif isinstance(active, (_GitWindow, DiffWindow, ModelsWindow, InstanceWindow)):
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
        return list(self.desktop.query(Window)) if self.desktop is not None else []

    def editors(self) -> list[EditorWindow]:
        return [w for w in self.windows() if isinstance(w, EditorWindow)]

    def explorer(self) -> ExplorerWindow | None:
        return next((w for w in self.windows() if isinstance(w, ExplorerWindow)), None)

    def outline(self) -> OutlineWindow | None:
        return next((w for w in self.windows() if isinstance(w, OutlineWindow)), None)

    def find_results_window(self) -> FindResultsWindow | None:
        return next((w for w in self.windows() if isinstance(w, FindResultsWindow)), None)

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

    def free_number(self) -> int:
        used = {w.number for w in self.windows()}
        return next((n for n in range(1, 10) if n not in used), 0)

    def raise_window(self, window: Window) -> None:
        self.desktop.current = window
        self.call_after_refresh(self._sync_frames)
        self.set_timer(0.1, self._sync_frames)  # a window mounted in the same moment draws its frame later

    def _sync_frames(self) -> None:
        """Only the active window has the double frame and its scroll bars; the Outline shows its editor."""
        current = self.active_window()
        for window in self.windows():
            if window.frame is not None:
                window.frame.active = window is current
        outline = self.outline()
        if isinstance(current, EditorWindow) and outline is not None and outline.source is not current:
            self._stop_outline_timer()
            outline.load(current)
        self.update_status()

    def action_window(self, number: int) -> None:
        for window in self.windows():
            if window.number == number:
                self.raise_window(window)
                return

    def _cycle(self, *, forward: bool) -> None:
        """F6 brings the bottom window up; Shift+F6 sends the top one down."""
        desktop = self.desktop
        if desktop is None or len(desktop._z_order) < 2:
            return
        if forward:
            self.raise_window(desktop._z_order[0])
        else:
            top = desktop._z_order.pop()
            desktop._z_order.insert(0, top)
            desktop._rebuild_layers()
            self.raise_window(desktop._z_order[-1])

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
            elif isinstance(window, (EditorWindow, _GitWindow, DiffWindow, ModelsWindow, InstanceWindow)) and self.editor_layout == "stack":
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

    def goto_location(self, path: Path | None, start: int, end: int | None = None) -> None:
        if path is not None:
            self._goto_location(path, start, end)

    @work(group="open")
    async def _goto_location(self, path: Path, start: int, end: int | None) -> None:
        window = await self.open_file(path)
        if window is not None:
            self.select_in_lf(window, start, end)

    def select_in_lf(self, window: EditorWindow, start: int, end: int | None = None) -> None:
        """``select_in`` for offsets counted in the text with ``\n`` newlines (Find in files reads files so):
        a file with ``\r\n`` newlines counts one more character per line in the editor."""
        text = window.editor.text.replace("\r\n", "\n").replace("\r", "\n")

        def location(offset: int) -> tuple[int, int]:
            offset = max(0, min(offset, len(text)))
            row = text.count("\n", 0, offset)
            return row, offset - (text.rfind("\n", 0, offset) + 1)

        self.raise_window(window)
        editor = window.editor
        editor.selection = Selection(location(start), location(end if end is not None else start))
        editor.call_after_refresh(editor.reveal_cursor)
        editor.focus()

    def select_in(self, window: EditorWindow, start: int, end: int | None = None) -> None:
        """Raise ``window`` and select [start, end) in it (offsets into its text)."""
        self.raise_window(window)
        editor = window.editor
        doc = editor.document
        editor.selection = Selection(doc.get_location_from_index(start),
                                     doc.get_location_from_index(end if end is not None else start))
        editor.call_after_refresh(editor.reveal_cursor)
        editor.focus()

    def on_descendant_focus(self, event: DescendantFocus) -> None:
        """A window became active: the frames, the status line and the Outline follow."""
        self._sync_frames()

    # ------------------------------------------------------------ the editor's events
    def editor_changed(self, window: EditorWindow) -> None:
        """Typing: the Outline, the Explorer's symbols and Git's gutter marks are redone once the keys stop."""
        self.git_editor_changed(window.editor)
        self.lsp_changed(window)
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
        if window.editor.diagnostics:
            self.update_status()  # the problem under the cursor, if any
        outline = self.outline()
        if outline is not None and outline.source is window and outline.text == window.editor.text:
            outline.follow_cursor(window.editor.cursor_location[0])

    def go_to_symbol(self, window: EditorWindow, symbol: Symbol) -> None:
        self.raise_window(window)
        window.editor.go_to(symbol.row, symbol.column, len(symbol.name))
        window.editor.focus()

    def on_directory_tree_file_selected(self, message: DirectoryTree.FileSelected) -> None:
        message.stop()
        self.run_command(Command.OPEN, message.path)

    def on_explorer_tree_member_selected(self, message) -> None:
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

    async def open_file(self, path: Path) -> EditorWindow | None:
        path = path.resolve()
        window = self.editor_for(path)
        if window is None:
            try:
                source = read_source(path)
            except FileProblem as exc:
                await self.run_dialog(information(_("Open File"), str(exc)))
                return None
            window = EditorWindow(source, root=self.folder, number=self.free_number())
            self.insert_window(window)
            self.layout_windows()
            self.refresh_git_state()  # its gutter marks
            self.lsp_changed(window)  # the language server learns of it (and starts with the first one)
            self.refresh_debug_marks()  # its breakpoints (and the debugger's bar, when it stopped there)
            outline = self.outline()
            if outline is not None:
                outline.load(window)
        self.raise_window(window)
        self.call_after_refresh(window.editor.focus)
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
        self.lsp_saved(window.path)
        explorer = self.explorer()
        if explorer is not None:
            explorer.explorer_tree.refresh_members(target)
            if new_place:
                await explorer.explorer_tree.reveal(target)
        self.notify(_("Saved {name}").format(name=window.display_name), timeout=2)
        self.update_status()
        self.refresh_git_state()  # the Explorer's marks, the border, the gutter (in the background)
        for view in self.git_windows():
            view.reload()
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

    def discard_editor(self, window: EditorWindow) -> None:
        """Close ``window`` without asking (its file was deleted or replaced, and it held no changes)."""
        outline = self.outline()
        window.close()
        self.lsp_closed(window.path)
        if outline is not None and outline.source is window:
            rest = [w for w in self.editors() if w is not window]
            outline.load(rest[-1] if rest else None)
        self.call_after_refresh(self.layout_windows)

    async def close_editor(self, window: EditorWindow) -> bool:
        """Close ``window``; with unsaved changes, ask first. False when the user kept it open."""
        if window.dirty:
            self.raise_window(window)
            answer = await self.run_dialog(save_changes(window.display_name))
            if answer == Command.CANCEL:
                return False
            if answer == Command.YES and not await self.save(window):
                return False
        self.discard_editor(window)
        return True

    async def close_window(self, window: Window) -> bool:
        if isinstance(window, EditorWindow):
            return await self.close_editor(window)
        window.close()
        self.call_after_refresh(self.layout_windows)
        return True

    # ------------------------------------------------------------ search
    def _initial_query(self, editor) -> str:
        selected = editor.selected_text
        if selected and "\n" not in selected:
            return selected
        row, col = editor.cursor_location
        for m in re.finditer(r"\w+", editor.document.get_line(row)):
            if m.start() <= col <= m.end():
                return m.group()
        return self.search_text

    async def search_dialog(self, window: EditorWindow, *, replace: bool) -> None:
        dialog = SearchDialog(replace=replace, query=self._initial_query(window.editor),
                              replacement=self.search_replacement, options=self.search_options)
        result = await self.run_dialog(dialog)
        if result not in (Command.OK, CM_CHANGE_ALL):
            return
        self.search_text, self.search_options = dialog.search_text, dialog.options
        if replace:
            self.search_replacement = dialog.replacement
        self.last_search = "replace" if replace else "find"
        await self.search(window, first=True, change_all=result == CM_CHANGE_ALL)

    def _select(self, editor, start: int, end: int) -> None:
        doc = editor.document
        editor.selection = Selection(doc.get_location_from_index(start), doc.get_location_from_index(end))
        editor.call_after_refresh(editor.reveal_cursor)

    async def search(self, window: EditorWindow, *, first: bool, change_all: bool = False) -> None:
        """Run the stored find / replace from the cursor (or the scope edge on the first run)."""
        editor, opts = window.editor, self.search_options
        try:
            pattern = compile_pattern(self.search_text, opts)
        except SearchError as exc:
            await self.run_dialog(information(_("Find"), str(exc)))
            return
        doc, text = editor.document, editor.text
        if first and opts.entire_scope:
            pos = len(text) if opts.backward else 0
        else:
            sel_start, sel_end = sorted((editor.selection.start, editor.selection.end))
            pos = doc.get_index_from_location(sel_start if opts.backward else sel_end)
        wrapped = False
        try:
            if self.last_search == "replace":
                count, found = await self._replace(editor, pattern, pos, change_all)
            else:
                m, wrapped = find_wrapping(text, pattern, pos, backward=opts.backward)
                found, count = m is not None, 0
                if m:
                    self._select(editor, m.start(), m.end())
        except SearchError as exc:
            await self.run_dialog(information(_("Find"), str(exc)))
            return
        self.raise_window(window)
        editor.focus()
        if not found:
            await self.run_dialog(information(_("Find"), _("Search string not found: {text}").format(
                text=self.search_text)))
        elif count > 1:
            self.notify(_("{count} occurrences replaced").format(count=count), timeout=2)
        elif wrapped:
            self.notify(_("Search wrapped around"), timeout=2)

    async def _replace(self, editor, pattern: re.Pattern[str], pos: int, change_all: bool) -> tuple[int, bool]:
        """Replace one occurrence, or all of them with ``change_all``. Returns (replaced, found)."""
        opts, repl, doc = self.search_options, self.search_replacement, editor.document
        loc = doc.get_location_from_index
        if change_all and not opts.prompt:
            # One edit, so a single undo restores everything.
            text = editor.text
            if opts.backward:
                new, count = replace_all(text[:pos], pattern, repl, opts)
                if count:
                    editor.replace(new, (0, 0), loc(pos), maintain_selection_offset=False)
            else:
                new, count = replace_all(text, pattern, repl, opts, start=pos)
                if count:
                    editor.replace(new[pos:], loc(pos), doc.end, maintain_selection_offset=False)
            return count, count > 0
        count, found, ask = 0, False, opts.prompt
        while (m := find(editor.text, pattern, pos, backward=opts.backward)) is not None:
            found = True
            self._select(editor, m.start(), m.end())
            if ask:
                answer = await self.run_dialog(replace_prompt())
                if answer == Command.CANCEL:
                    break
                if answer == CM_CHANGE_ALL:
                    ask, change_all = False, True
                elif answer == Command.NO:
                    pos = m.start() if opts.backward else m.end()
                    if change_all:
                        continue
                    break
            new = expand(m, repl, opts)
            result = editor.replace(new, loc(m.start()), loc(m.end()), maintain_selection_offset=False)
            editor.selection = Selection(loc(m.start()), result.end_location)
            count += 1
            pos = m.start() if opts.backward else m.start() + len(new)
            if not change_all:
                break
        return count, found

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
        window = self.active_window()
        editor = self.active_editor()
        explorer = self.explorer()
        if command in (Command.CUT, Command.COPY, Command.PASTE) and isinstance(window, ExplorerWindow):
            # Edit > Cut / Copy / Paste on the Explorer: its files and folders
            self.tree_action(window.explorer_tree,
                             {Command.CUT: "cut", Command.COPY: "copy", Command.PASTE: "paste"}[command])
            return
        if command == Command.QUIT:
            for each in self.editors():
                if not await self.close_editor(each):
                    return
            self.exiting = True  # nothing starts a server again (a document change on its way)
            await self.lsp_stop()
            await self.debug_quit()
            self.exit(0)
        elif command == Command.MENU:
            if isinstance(self.menu_bar, DropMenuBar):
                self.menu_bar.open_first()
        elif command == Command.CLOSE:
            target = info if isinstance(info, Window) else window
            if target is not None:
                await self.close_window(target)
        elif command == Command.CLOSE_ALL:
            for each in list(self.windows()):
                if not await self.close_window(each):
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
        elif command in DEBUG_COMMANDS:
            await self.debug_command(command, info)
        elif command == Command.NEXT:
            self._cycle(forward=True)
        elif command == Command.PREV:
            self._cycle(forward=False)
        elif command == Command.ZOOM:
            if window is not None:
                window.toggle_zoom()
        elif command in (Command.TILE, Command.CASCADE):
            self.editor_layout = "tile" if command == Command.TILE else "cascade"
            self.layout_windows()
        elif editor is None:
            return  # the rest needs an editor
        elif command == Command.SAVE:
            await self.save(editor)
        elif command == Command.SAVE_AS:
            await self.save_as(editor)
        elif command == Command.SAVE_ALL:
            for each in self.editors():
                if each.dirty and not await self.save(each):
                    return
        elif command == CM_FIND:
            await self.search_dialog(editor, replace=False)
        elif command == CM_REPLACE:
            await self.search_dialog(editor, replace=True)
        elif command == CM_FIND_AGAIN:
            if not self.search_text:
                await self.search_dialog(editor, replace=False)
            else:
                await self.search(editor, first=False)
        elif command == CM_GOTO_LINE:
            await self.goto_line(editor)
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
