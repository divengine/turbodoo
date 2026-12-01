# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/runner.py (PickList, DEBUG_CSS, _ListWindow, CallStackWindow;
# from RunMixin: _run_init, debugging, paused, _script_to_run, debug_start, sync_breakpoints, debug_resume,
# _debug_paused, _debug_ended, debug_reset, debug_hint, refresh_debug_marks, toggle_breakpoint, select_frame,
# refresh_debug_windows), 0505ed5a5cdcd2dcbaa035cfb711a845dad25e77;
# changes: Python through debugpy and the Debug Adapter Protocol (turbodoo.services.debug) instead of PHP with
# Xdebug; the session's events update the IDE as they come (the program runs while the IDE stays usable)
# instead of awaiting each resume; a Variables window of expandable scopes instead of Watches; the program's
# output in its own window (a traceback's lines go to their place); Odoo server targets confirmed before they
# start; no web requests, Function tests, run without the debugger or evaluate dialog.
"""The Python debugger in the IDE, the Turbo Pascal way.

``DebugMixin`` is part of the app. Ctrl+F8 (or a click on the line number) sets or removes a breakpoint;
Ctrl+F9 runs the program under debugpy until a breakpoint (and goes on from one); F7 traces into, F8
steps over, Shift+F8 steps out; Ctrl+F2 ends the program (program reset). The line about to run is the
cyan bar, the breakpoints are red. While it is stopped the Call stack and Variables windows show where
and with what (Enter on a frame shows its line; Enter on a variable unfolds its members), and the
Output window shows what it printed.

The program is the active Python file, unless Run > Program and arguments chose another (with its
arguments and working directory) or Run > Odoo server chose an Odoo server; an Odoo server is shown,
command line and all, and confirmed before every start. No database is ever chosen for the user.
"""

from __future__ import annotations

from pathlib import Path

from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from textual_vision.list_box import ListBox
from turboframe.ui.filter import Filtered, FilteredList
from turboframe.ui.windows import LocationsWindow, MessageItem, WheelList, _TVWindow

from turbodoo.core.dap import split_arguments, traceback_place
from turbodoo.i18n import _
from turbodoo.services import debug as dbg
from turbodoo.services.debug import DebugError, DebugSession, Frame, Target, Variable
from turbodoo.tui.dialogs import MessageBox, _Dialog, information, shown_path

(CM_RUN, CM_STEP_INTO, CM_STEP_OVER, CM_STEP_OUT, CM_RESET, CM_RESTART, CM_PAUSE, CM_BREAKPOINT,
 CM_CLEAR_BREAKPOINTS, CM_PROGRAM, CM_ODOO, CM_CALL_STACK, CM_VARIABLES, CM_OUTPUT) = (
    Command.USER + n for n in range(301, 315))
DEBUG_COMMANDS = {CM_RUN, CM_STEP_INTO, CM_STEP_OVER, CM_STEP_OUT, CM_RESET, CM_RESTART, CM_PAUSE, CM_BREAKPOINT,
                  CM_CLEAR_BREAKPOINTS, CM_PROGRAM, CM_ODOO, CM_CALL_STACK, CM_VARIABLES, CM_OUTPUT}
CM_START = Command.USER + 320  # the confirmation's Start button

DEBUG_HINT = _("F7 · F8 · Shift+F8 step · Ctrl+F9 run · Ctrl+F2 reset")
NOT_STOPPED = _("The program is running: Ctrl+F2 ends it")
MEMBERS = 300  # members of one variable shown


# Turbo Pascal's debugger windows: all cyan, black text, the chosen line white on red
# (in the Borland palettes: the colours are the palette's debug-* roles).


class PickList(WheelList, FilteredList, ListBox):
    DEFAULT_CSS = """
    PickList { background: $turbodoo-debug-bg; }
    PickList > .list-viewer--normal { color: $turbodoo-debug-text; background: $turbodoo-debug-bg; }
    PickList > .list-viewer--focused { color: $turbodoo-debug-selected; background: $turbodoo-debug-selected-bg; }
    """
    can_focus = True

    def select_item(self, item: int) -> None:
        super().select_item(item)
        window = next((a for a in self.ancestors if isinstance(a, _ListWindow)), None)
        if window is not None:
            window.activate(self.original(item))

    def on_click(self, event) -> None:
        if event.chain >= 2:
            self.select_item(self.focused)


DEBUG_CSS = """
    {name} {{ background: $turbodoo-debug-bg; }}
    {name} IndicatorFrame .frame--active {{ color: $turbodoo-debug-frame; }}
    {name} IndicatorFrame .frame--passive {{ color: $turbodoo-debug-frame-passive; }}
    {name} IndicatorFrame .frame--title {{ color: $turbodoo-debug-title; }}
"""


class _ListWindow(_TVWindow):
    EMPTY = _("(not running)")

    def __init__(self, title: str, number: int = 0) -> None:
        super().__init__(title, number=number)
        self.list = PickList([])
        self.lines: list[str] = []

    def compose_content(self) -> ComposeResult:
        yield Filtered(self.list)

    def show(self, lines: list[str], keep: int | None = None) -> None:
        if lines == self.lines and keep is None:
            return
        if keep is None:
            keep = self.list.current if self.lines and len(lines) == len(self.lines) else 0
        self.lines = lines or [self.EMPTY]
        self.list.set_list(self.lines)
        if keep > 0:
            self.list.focus_original(min(keep, len(self.lines) - 1))

    def activate(self, index: int) -> None:
        pass


class CallStackWindow(_ListWindow):
    """Where the program is: the innermost call first. Enter shows a frame (and its variables)."""

    DEFAULT_CSS = DEBUG_CSS.format(name="CallStackWindow")
    HINT = _("Enter show the call and its variables")

    def __init__(self, number: int = 0) -> None:
        super().__init__(_("Call stack"), number=number)

    def activate(self, index: int) -> None:
        self.app.run_worker(self.app.select_frame(index), group="debug-view")  # type: ignore[attr-defined]


class VariablesWindow(_ListWindow):
    """The variables of the frame shown: its scopes (Locals unfolded), Enter unfolds or folds a member."""

    DEFAULT_CSS = DEBUG_CSS.format(name="VariablesWindow")
    HINT = _("Enter unfold or fold · type to filter")

    def __init__(self, number: int = 0) -> None:
        super().__init__(_("Variables"), number=number)
        self.rows: list[tuple[int, Variable, bool]] = []  # (depth, variable, unfolded)

    def activate(self, index: int) -> None:
        self.app.run_worker(self.app.unfold_variable(index), group="debug-view")  # type: ignore[attr-defined]


def variable_lines(rows: list[tuple[int, Variable, bool]]) -> list[str]:
    lines = []
    for depth, var, unfolded in rows:
        mark = ("▼ " if unfolded else "► ") if var.reference else "  "
        text = var.name if not var.value else f"{var.name} = {' '.join(var.value.split())}"
        lines.append("  " * depth + mark + text)
    return lines


class OutputWindow(LocationsWindow):
    """What the debugged program printed (stderr too); Enter on a traceback's line goes there."""

    EMPTY = _("(no output yet)")
    HINT = _("Enter on a traceback line go to it · type to filter")

    def __init__(self, number: int = 0) -> None:
        super().__init__(_("Output"), number=number)
        self.places: dict[int, tuple[Path, int]] = {}

    def show_lines(self, header: list[str], lines: list[tuple[str, str]], footer: list[str]) -> None:
        items = [MessageItem(text) for text in header]
        self.places = {}
        for category, text in lines:
            place = traceback_place(text)
            if place is not None:
                self.places[len(items)] = (Path(place[0]), place[1])
            items.append(MessageItem(text))
        items += [MessageItem(text) for text in footer]
        follow = not self.list.has_focus or self.list.current >= len(self.items) - 1
        self.show(items)
        if follow and self.items:
            self.list.focus_original(len(self.items) - 1)

    def activate(self, index: int) -> None:
        place = self.places.get(index)
        if place is not None and place[0].is_file():
            self.app.call_later(self.app.debug_go_to, place[0], place[1])  # type: ignore[attr-defined]


# ---------------------------------------------------------------- dialogs
def _line(text: str = "") -> InputLine:
    line = InputLine(max_len=4096)
    line.data = text
    return line


class _TargetDialog(_Dialog):
    DEFAULT_CSS = """
    _TargetDialog { width: 84; }
    _TargetDialog InputLine { width: 1fr; }
    _TargetDialog .dlg-hint { color: $text-muted; background: $surface; height: auto; margin-top: 1; }
    """

    def __init__(self, title: str, hint: str) -> None:
        super().__init__(title=title)
        self.hint = Static(hint, classes="dlg-hint", markup=False)
        self.target: Target | None = None

    def buttons(self) -> ComposeResult:
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def problem(self, text: str) -> bool:
        self.hint.update(text)
        self.app.bell()
        return False

    @staticmethod
    def path_of(text: str, base: Path) -> Path | None:
        text = text.strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return path if path.is_absolute() else base / path


class ProgramDialog(_TargetDialog):
    """Run > Program and arguments: the Python file the debugger starts, with what."""

    def __init__(self, python: Path | None, program: Path | None, args: str, cwd: Path | None, base: Path) -> None:
        super().__init__(_("Program and arguments"),
                         _("Python: {path}").format(path=shown_path(python)) if python is not None else
                         _("No Python interpreter: choose one in Options > Python and Odoo."))
        self.styles.height = 17
        self.python = python
        self.base = base
        self.program = _line(str(program) if program is not None else "")
        self.args = _line(args)
        self.cwd = _line(str(cwd) if cwd is not None else "")

    def compose_content(self) -> ComposeResult:
        yield Label(_("~P~ython file to debug"), link=self.program)
        yield self.program
        yield Label(_("~A~rguments (as in a shell: quotes keep spaces)"), link=self.args)
        yield self.args
        yield Label(_("~W~orking directory (empty: the file's folder)"), link=self.cwd)
        yield self.cwd
        yield from self.buttons()

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        program = self.path_of(self.program.data, self.base)
        cwd = self.path_of(self.cwd.data, self.base)
        if self.python is None:
            return self.problem(_("No Python interpreter: choose one in Options > Python and Odoo."))
        if program is None or not program.is_file():
            return self.problem(_("Name a Python file that exists."))
        if cwd is not None and not cwd.is_dir():
            return self.problem(_("{path} is not a folder.").format(path=cwd))
        try:
            args = split_arguments(self.args.data)
        except ValueError as exc:
            return self.problem(str(exc))
        self.target = dbg.script_target(self.python, program, args, cwd)
        return True


class OdooDialog(_TargetDialog):
    """Run > Odoo server: an Odoo server of the configured checkout, on one database the user names."""

    def __init__(self, setup, database: str, config: str, args: str, base: Path) -> None:
        super().__init__(_("Odoo server"), _("Odoo: {path} · Python: {python}").format(
            path=shown_path(setup.community) if setup.community else _("(none)"),
            python=shown_path(setup.python) if setup.python else _("(none)")))
        self.styles.height = 20
        self.setup = setup
        self.base = base
        self.database = _line(database)
        self.config = _line(config)
        self.args = _line(args)
        self.cwd = _line("")

    def compose_content(self) -> ComposeResult:
        yield Label(_("~D~atabase (a local development one: Turbodoo never chooses it)"), link=self.database)
        yield self.database
        yield Label(_("~C~onfiguration file (optional: -c; passwords go there or in ~/.pgpass)"), link=self.config)
        yield self.config
        yield Label(_("More ~a~rguments (e.g. -u my_module --dev xml)"), link=self.args)
        yield self.args
        yield Label(_("~W~orking directory (empty: the Community checkout)"), link=self.cwd)
        yield self.cwd
        yield from self.buttons()

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        try:
            args = split_arguments(self.args.data)
            self.target = dbg.odoo_target(self.setup, self.database.data, config=self.path_of(self.config.data, self.base),
                                          args=args, cwd=self.path_of(self.cwd.data, self.base))
        except ValueError as exc:
            return self.problem(str(exc))
        return True


class StartBox(MessageBox):
    """A message box whose buttons plain letters do not press: text typed by mistake (or meant for the window
    behind it) never starts a program; Enter on Start, Tab, Esc or the mouse do."""

    def on_key(self, event: events.Key) -> None:
        if event.character and len(event.character) == 1 and event.character.isprintable():
            event.prevent_default()  # not MessageBox's: its letters press buttons


def confirm_start(target: Target, server: dbg.DatabaseServer | None = None) -> MessageBox:
    """What starts, before it starts: the target, the database's name and server, the configuration, the
    interpreter, where, and the whole command line. An Odoo server whose database server is remote or unverified
    starts only on purpose: Cancel is the default button, and the other one says where it goes (or "anyway")."""
    lines = [_("Target: {title}").format(title=target.title)]
    if target.database:
        lines += [_("Database name: {name} (-d and --db-filter: only this name)").format(name=target.database),
                  _("Database server: {server}").format(server=server.shown if server else _("unverified")),
                  _("Configuration: {config}").format(config=server.config if server else _("unverified"))]
    lines += [_("Python: {path}").format(path=target.python),
              _("Working directory: {path}").format(path=target.directory),
              "", _("Command:"), target.shown]
    warnings = dbg.odoo_warnings(server) if server is not None else []
    if warnings:
        lines += ["", *(_("WARNING: {text}").format(text=w) for w in warnings)]
    buttons = [(_("~S~tart"), CM_START, "start"), (_("Cancel"), Command.CANCEL, "cancel")]
    if target.odoo and (server is None or server.state != "local"):  # Enter cancels: Start only on purpose
        start = (_("Start on {host}").format(host=(server.host or "?")[:24]) if server is not None
                 and server.state == "remote" else _("Start anyway"))
        buttons = [(_("Cancel"), Command.CANCEL, "cancel"), (start, CM_START, "start")]
    return StartBox(_("Start the debugger"), "\n".join(lines), buttons, width=84)


def _ended_text(session: DebugSession) -> str:
    if session.reset:
        return _("── program reset ──")
    code = session.exit_code
    return _("── ended, exit code {code} ──").format(code="?" if code is None else code)


# ---------------------------------------------------------------- the mixin
class DebugMixin:
    """Breakpoints, the debugged program, its stack, variables and output (mixed into the app)."""

    def _debug_init(self) -> None:
        self.debug_session: DebugSession | None = None
        self.debug_target: Target | None = None  # chosen in Run > Program and arguments, or Run > Odoo server
        self.breakpoints: dict[Path, set[int]] = {}  # file -> 1-based lines
        self.debug_frame = 0  # the frame Variables shows (index in _frames)
        self._frames: list[Frame] = []
        self._debug_starting = False
        self._output_timer = None
        self._odoo_fields = ("", "", "")  # what the Odoo dialog had (database, config, arguments)
        self._program_args: dict[Path, str] = {}

    # ------------------------------------------------------------ state
    @property
    def debugging(self) -> bool:
        return self.debug_session is not None and self.debug_session.running

    @property
    def paused(self) -> bool:
        return self.debug_session is not None and self.debug_session.paused

    def debug_hint(self) -> str | None:
        session = self.debug_session
        if session is None:
            return None
        name = session.target.title
        if session.state == "starting":
            return _("Starting {name}... · Ctrl+F2 reset").format(name=name)
        if session.state == "running":
            return _("Running {name} · Ctrl+F9 pauses at a breakpoint · Ctrl+F2 reset").format(name=name)
        if session.state == "stopped":
            where = session.location
            place = f"{where.path.name}:{where.line}" if where is not None and where.path else "?"
            why = _(" ({text})").format(text=session.description) if session.reason == "exception" and session.description else ""
            return _("Paused at {place}{why} · {keys}").format(place=place, why=why, keys=DEBUG_HINT)
        return None

    # ------------------------------------------------------------ windows
    def call_stack_window(self) -> CallStackWindow | None:
        return next((w for w in self.windows() if isinstance(w, CallStackWindow)), None)  # type: ignore[attr-defined]

    def variables_window(self) -> VariablesWindow | None:
        return next((w for w in self.windows() if isinstance(w, VariablesWindow)), None)  # type: ignore[attr-defined]

    def output_window(self) -> OutputWindow | None:
        return next((w for w in self.windows() if isinstance(w, OutputWindow)), None)  # type: ignore[attr-defined]

    def debug_windows(self) -> list[_TVWindow]:
        return [w for w in (self.call_stack_window(), self.variables_window()) if w is not None]

    def _open(self, kind) -> _TVWindow:
        window = next((w for w in self.windows() if isinstance(w, kind)), None)  # type: ignore[attr-defined]
        if window is None:
            from textual_vision.constants import OptionFlag

            window = kind(number=self.free_number())  # type: ignore[attr-defined]
            window.tv_options &= ~OptionFlag.TILEABLE
            self.insert_window(window)  # type: ignore[attr-defined]
            self.layout_windows()  # type: ignore[attr-defined]
        return window

    def show_debug_windows(self) -> None:
        """Call stack and Variables at the right (over the Outline), Output along the bottom."""
        self._open(OutputWindow)
        self._open(CallStackWindow)
        self._open(VariablesWindow)
        self.refresh_output()
        self.run_worker(self.refresh_debug_windows(), group="debug-view", exclusive=True)  # type: ignore[attr-defined]

    def _show_one(self, kind) -> None:
        window = self._open(kind)
        if kind is OutputWindow:
            self.refresh_output()
        else:
            self.run_worker(self.refresh_debug_windows(), group="debug-view", exclusive=True)  # type: ignore[attr-defined]
        self.raise_window(window)  # type: ignore[attr-defined]
        self.call_after_refresh(window.list.focus)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ breakpoints
    def refresh_debug_marks(self) -> None:
        session = self.debug_session
        location = session.location if session is not None and session.paused else None
        for window in self.editors():  # type: ignore[attr-defined]
            rows = {line - 1 for line in self.breakpoints.get(window.path, ())}
            here = (location.line - 1 if location is not None and dbg.same_file(location.path, window.path)
                    else None)
            window.editor.set_debug_marks(rows, here)

    def toggle_breakpoint_at(self, editor, row: int) -> None:
        """A click on a line number (or Ctrl+F8 on the cursor's line)."""
        window = next((w for w in self.editors() if w.editor is editor), None)  # type: ignore[attr-defined]
        if window is None or editor.language != "python":
            return
        lines = self.breakpoints.setdefault(window.path, set())
        lines.symmetric_difference_update({row + 1})
        if not lines:
            del self.breakpoints[window.path]
        self.refresh_debug_marks()
        if self.debugging:
            self.run_worker(self._sync_breakpoints(window.path), group="debug-breakpoints")  # type: ignore[attr-defined]

    async def _sync_breakpoints(self, path: Path) -> None:
        session = self.debug_session
        if session is not None and session.state in ("running", "stopped"):
            try:
                await session.set_breakpoints(path, self.breakpoints.get(path, set()))
            except DebugError as exc:
                self.notify(str(exc), severity="warning", timeout=3)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ targets
    async def _target_to_start(self) -> Target | None:
        """The chosen target, else the active Python file; None after telling why not."""
        if self.debug_target is not None:
            return self.debug_target
        window = self.active_editor()  # type: ignore[attr-defined]
        if window is None or window.editor.language != "python":
            await self.run_dialog(information(_("Debug"), _(  # type: ignore[attr-defined]
                "Open the Python file to debug, or choose one in Run > Program and arguments (or Run > Odoo "
                "server).")))
            return None
        python = dbg.default_python(self.effective_setup())  # type: ignore[attr-defined]
        if python is None:
            await self.run_dialog(information(_("Debug"), _(  # type: ignore[attr-defined]
                "No Python interpreter was found: choose one in Options > Python and Odoo.")))
            return None
        return dbg.script_target(python, window.path)

    async def choose_program(self) -> None:
        window = self.active_editor()  # type: ignore[attr-defined]
        current = self.debug_target if self.debug_target is not None and not self.debug_target.odoo else None
        program = current.program if current else (window.path if window is not None and window.editor.language == "python" else None)
        base = self.folder or Path.cwd()  # type: ignore[attr-defined]
        dialog = ProgramDialog(dbg.default_python(self.effective_setup()), program,  # type: ignore[attr-defined]
                               self._program_args.get(program, "") if program else "", current.cwd if current else None,
                               base)
        if await self.run_dialog(dialog) != Command.OK or dialog.target is None:  # type: ignore[attr-defined]
            return
        self.debug_target = dialog.target
        self._program_args[dialog.target.program] = dialog.args.data
        self.notify(_("Ctrl+F9 debugs {name}").format(name=dialog.target.program.name), timeout=2)  # type: ignore[attr-defined]

    async def choose_odoo(self) -> None:
        setup = self.effective_setup()  # type: ignore[attr-defined]
        database, config, args = self._odoo_fields
        dialog = OdooDialog(setup, database, config, args, self.folder or Path.cwd())  # type: ignore[attr-defined]
        if await self.run_dialog(dialog) != Command.OK or dialog.target is None:  # type: ignore[attr-defined]
            return
        self._odoo_fields = (dialog.database.data.strip(), dialog.config.data.strip(), dialog.args.data.strip())
        self.debug_target = dialog.target
        if self.debugging:
            self.notify(_("Ctrl+F2 ends the program being debugged; Ctrl+F9 then starts Odoo"), timeout=3)  # type: ignore[attr-defined]
            return
        await self.debug_start()

    # ------------------------------------------------------------ start, stop
    async def debug_start(self, *, stop_on_entry: bool = False, target: Target | None = None,
                          confirmed: bool = False) -> bool:
        if self._debug_starting or self.debugging:
            return False
        target = target or await self._target_to_start()
        if target is None:
            return False
        if target.odoo and not confirmed:
            box = confirm_start(target, dbg.database_server(target))
            if await self.run_dialog(box) != CM_START:  # type: ignore[attr-defined]
                return False
        if dbg.find_adapter() is None:
            await self.run_dialog(information(_("Debug"), dbg.INSTALL))  # type: ignore[attr-defined]
            return False
        for window in self.editors():  # type: ignore[attr-defined]  # Python runs what is on disk
            if window.dirty and window.editor.language == "python" and not await self.save(window):  # type: ignore[attr-defined]
                return False
        self._debug_starting = True
        session = DebugSession(target)
        session.on_change = lambda kind: self._debug_event(session, kind)
        self.debug_session = session
        self._frames, self.debug_frame = [], 0
        self.show_debug_windows()
        self.update_status()  # type: ignore[attr-defined]
        try:
            with self.busy(_("Starting {name} in the debugger...").format(name=target.title)):  # type: ignore[attr-defined]
                await session.start(self.breakpoints, stop_on_entry=stop_on_entry)
        except DebugError as exc:
            self.refresh_output()
            await self.run_dialog(information(_("Debug"), str(exc)))  # type: ignore[attr-defined]
            return False
        finally:
            self._debug_starting = False
            self.update_status()  # type: ignore[attr-defined]
        return True

    async def debug_stop(self) -> None:
        """Ctrl+F2 (program reset): end the program being debugged."""
        session = self.debug_session
        if session is None or session.state == "ended":
            self.notify(_("No program is being debugged"), timeout=1.5)  # type: ignore[attr-defined]
            return
        with self.busy(_("Ending {name}...").format(name=session.target.title)):  # type: ignore[attr-defined]
            await session.stop()

    async def debug_restart(self) -> None:
        session = self.debug_session
        target = session.target if session is not None else None
        running = session is not None and session.running
        if running:
            await session.stop()
        # the same target; one still running was confirmed when it started, one that ended is asked again
        await self.debug_start(target=target, confirmed=running)

    async def debug_resume(self, how: str) -> None:
        """``continue``, ``next``, ``stepIn`` or ``stepOut``; with no program yet, Ctrl+F9 starts it and F7 / F8
        start it stopped on its first line."""
        session = self.debug_session
        if session is None or not session.running:
            if how != "stepOut":
                await self.debug_start(stop_on_entry=how != "continue")
            return
        if not session.paused:
            self.notify(NOT_STOPPED if session.state == "running" else _("Starting..."), timeout=2)  # type: ignore[attr-defined]
            return
        try:
            await session.resume(how)
        except DebugError as exc:
            self.notify(str(exc), severity="warning", timeout=3)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ the session's events
    def _debug_event(self, session: DebugSession, kind: str) -> None:
        if session is not self.debug_session:
            return  # an earlier session's last words
        if kind == "output":
            if self._output_timer is None:
                self._output_timer = self.set_timer(0.15, self._output_due)  # type: ignore[attr-defined]
            return
        if kind == "stopped":
            self.run_worker(self._debug_stopped(session), group="debug-view", exclusive=True)  # type: ignore[attr-defined]
        elif kind == "ended":
            self.run_worker(self._debug_ended(session), group="debug-view", exclusive=True)  # type: ignore[attr-defined]
        else:
            self.refresh_debug_marks()
            self.run_worker(self.refresh_debug_windows(), group="debug-view", exclusive=True)  # type: ignore[attr-defined]
        self.update_status()  # type: ignore[attr-defined]

    def _output_due(self) -> None:
        self._output_timer = None
        self.refresh_output()

    async def _debug_stopped(self, session: DebugSession) -> None:
        try:
            self._frames = await session.stack()
        except DebugError:
            self._frames = []
        self.debug_frame = 0
        if session.reason == "exception" and session.description:
            self.notify(_("Exception: {text}").format(text=session.description), severity="error", timeout=5)  # type: ignore[attr-defined]
        await self._show_frame(focus=True)
        self.refresh_output()

    async def _debug_ended(self, session: DebugSession) -> None:
        self._frames = []
        self.refresh_debug_marks()
        await self.refresh_debug_windows()
        self.refresh_output()
        self.update_status()  # type: ignore[attr-defined]
        self.notify(f"{session.target.title}: {_ended_text(session).strip('─ ')}", timeout=3)  # type: ignore[attr-defined]

    async def _show_frame(self, *, focus: bool) -> None:
        """The frame chosen (the innermost one at a stop) in its editor, and its variables."""
        frames = self._frames
        if 0 <= self.debug_frame < len(frames):
            where = frames[self.debug_frame].location
            if where.path is not None and where.path.is_file():
                await self.debug_go_to(where.path, where.line, focus=focus)
        self.refresh_debug_marks()
        await self.refresh_debug_windows(variables=True)

    async def debug_go_to(self, path: Path, line: int, *, focus: bool = True) -> None:
        window = await self.open_file(path)  # type: ignore[attr-defined]
        if window is not None:
            window.editor.go_to(line - 1)
            if focus:
                self.raise_window(window)  # type: ignore[attr-defined]
                self.call_after_refresh(window.editor.focus)  # type: ignore[attr-defined]
            self.refresh_debug_marks()

    async def select_frame(self, index: int) -> None:
        """Enter on a call: its line in the editor; Variables shows its variables."""
        if not self.paused or not 0 <= index < len(self._frames):
            return
        self.debug_frame = index
        await self._show_frame(focus=False)

    # ------------------------------------------------------------ the windows' contents
    def refresh_output(self) -> None:
        window = self.output_window()
        session = self.debug_session
        if window is None or session is None:
            return
        header = [f"$ {session.target.shown}"]
        footer = []
        if session.state == "ended":
            footer.append(_ended_text(session))
        window.show_lines(header, session.output, footer)

    async def refresh_debug_windows(self, *, variables: bool = True) -> None:
        stack, values = self.call_stack_window(), self.variables_window()
        session = self.debug_session if self.paused else None
        if stack is not None:
            lines = []
            for i, frame in enumerate(self._frames if session is not None else []):
                where = frame.location
                place = f"{where.path.name if where.path else '?'}:{where.line}"
                lines.append(f"{'►' if i == self.debug_frame else ' '} {frame.name}  {place}")
            stack.show(lines, keep=self.debug_frame if session is not None else 0)
        if values is not None and variables:
            rows: list[tuple[int, Variable, bool]] = []
            if session is not None and 0 <= self.debug_frame < len(self._frames):
                try:
                    scopes = await session.scopes(self._frames[self.debug_frame].id)
                    for n, scope in enumerate(scopes):
                        rows.append((0, scope, n == 0))
                        if n == 0:
                            rows += [(1, v, False) for v in (await session.variables(scope.reference))[:MEMBERS]]
                except DebugError as exc:
                    rows = [(0, Variable(str(exc), ""), False)]
            values.rows = rows
            values.show(variable_lines(rows), keep=0)

    async def unfold_variable(self, index: int) -> None:
        window, session = self.variables_window(), self.debug_session
        if window is None or session is None or not session.paused or not 0 <= index < len(window.rows):
            return
        depth, var, unfolded = window.rows[index]
        if not var.reference:
            return
        rows = window.rows
        if unfolded:
            end = index + 1
            while end < len(rows) and rows[end][0] > depth:
                end += 1
            rows[index:end] = [(depth, var, False)]
        else:
            try:
                members = (await session.variables(var.reference))[:MEMBERS]
            except DebugError as exc:
                self.notify(str(exc), severity="warning", timeout=3)  # type: ignore[attr-defined]
                return
            rows[index:index + 1] = [(depth, var, True), *((depth + 1, m, False) for m in members)]
        window.show(variable_lines(rows), keep=index)

    # ------------------------------------------------------------ commands
    async def debug_command(self, command: int, info: object = None) -> None:
        if command == CM_RUN:
            await self.debug_resume("continue")
        elif command == CM_STEP_INTO:
            await self.debug_resume("stepIn")
        elif command == CM_STEP_OVER:
            await self.debug_resume("next")
        elif command == CM_STEP_OUT:
            await self.debug_resume("stepOut")
        elif command == CM_PAUSE:
            if self.debug_session is not None and self.debug_session.state == "running":
                try:
                    await self.debug_session.pause()
                except DebugError as exc:
                    self.notify(str(exc), severity="warning", timeout=3)  # type: ignore[attr-defined]
        elif command == CM_RESET:
            await self.debug_stop()
        elif command == CM_RESTART:
            await self.debug_restart()
        elif command == CM_BREAKPOINT:
            window = self.active_editor()  # type: ignore[attr-defined]
            if window is None or window.editor.language != "python":
                self.notify(_("Breakpoints go on the lines of a Python file"), timeout=2)  # type: ignore[attr-defined]
                return
            self.toggle_breakpoint_at(window.editor, window.editor.cursor_location[0])
        elif command == CM_CLEAR_BREAKPOINTS:
            paths = list(self.breakpoints)
            self.breakpoints.clear()
            self.refresh_debug_marks()
            for path in paths:
                await self._sync_breakpoints(path)
        elif command == CM_PROGRAM:
            await self.choose_program()
        elif command == CM_ODOO:
            await self.choose_odoo()
        elif command == CM_CALL_STACK:
            self._show_one(CallStackWindow)
        elif command == CM_VARIABLES:
            self._show_one(VariablesWindow)
        elif command == CM_OUTPUT:
            self._show_one(OutputWindow)

    async def debug_quit(self) -> None:
        """The app closes: the program being debugged ends with it."""
        session = self.debug_session
        if session is not None and session.state != "ended":
            await session.stop()
