# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/run/dbgp.py (DebugError, Location, Frame, DebugSession: its states,
# start, stop, _shutdown), 0505ed5a5cdcd2dcbaa035cfb711a845dad25e77;
# changes: the Debug Adapter Protocol with debugpy's adapter instead of PHP's DBGp with Xdebug (requests and
# events over the adapter's stdin/stdout, not a socket Xdebug connects to); threads, scopes and expandable
# variables; Python and Odoo launch targets; the debugged process found by its process id and ended with it.
"""Python debugging through debugpy and the Debug Adapter Protocol (DAP).

``DebugSession`` starts debugpy's adapter (``python -m debugpy.adapter``) and talks DAP with it over its
stdin and stdout. The adapter starts the program with the chosen interpreter (any Python 3.8+: debugpy
brings itself along, the program's environment needs no debugpy), stops it at the breakpoints and
reports what happens as events; the session keeps the state the IDE shows (running, stopped where,
the program's output) and calls ``on_change`` whenever it changes.

A ``Target`` is what to start: a Python file with its arguments, or an Odoo server
(``odoo_target``: its ``odoo-bin``, addons path and one explicitly named database). Nothing in a
target or in the session's output carries a password: ``odoo_target`` refuses one on the command line.
"""

from __future__ import annotations

import asyncio
import atexit
import importlib.util
import os
import re
import shutil
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from turbodoo.core.dap import Framer, ProtocolError, command_line, encode
from turbodoo.i18n import _
from turbodoo.services import children
from turbodoo.services.lsp import PythonSetup

INSTALL = _("The debugger needs debugpy: install Turbodoo with its Python extra\n"
            "(uv tool install 'turbodoo[python]', or pip install debugpy where Turbodoo runs).")
REPLY_TIMEOUT = 15.0  # seconds an answer of the adapter may take
START_TIMEOUT = 60.0  # seconds until the program runs (an Odoo server imports a lot under the debugger)
OUTPUT_LINES = 5000  # the program's last lines kept
_DATABASE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
# Odoo's options that carry a password: they go in the configuration file (or ~/.pgpass), never here.
_SECRET_OPTIONS = ("-w", "--db_password", "--db-password")


_debuggees: set[int] = set()  # the programs being debugged: they end with Turbodoo (see _kill_debuggees)


class DebugError(RuntimeError):
    """The adapter refused a request, or could not be started, or did not answer."""


@dataclass(frozen=True)
class Location:
    path: Path | None
    line: int  # 1-based


@dataclass(frozen=True)
class Frame:
    id: int
    name: str
    location: Location


@dataclass
class Variable:
    name: str
    value: str
    type: str = ""
    reference: int = 0  # > 0: it has members (the adapter's variablesReference)


@dataclass(frozen=True)
class Target:
    """What the debugger starts: ``python program *args`` in ``cwd``."""

    python: Path
    program: Path
    args: tuple[str, ...] = ()
    cwd: Path | None = None
    database: str | None = None  # an Odoo server's one database
    odoo: bool = False

    @property
    def argv(self) -> list[str]:
        return [str(self.python), str(self.program), *self.args]

    @property
    def directory(self) -> Path:
        return self.cwd or self.program.parent

    @property
    def shown(self) -> str:
        """The command line, as the user is shown it before it starts."""
        return command_line(self.argv)

    @property
    def title(self) -> str:
        return _("Odoo ({database})").format(database=self.database) if self.odoo else self.program.name

    def launch(self, *, stop_on_entry: bool = False) -> dict:
        """debugpy's ``launch`` arguments."""
        return {"stopOnEntry": stop_on_entry,
            "name": self.title, "type": "python", "request": "launch",
            "program": str(self.program), "args": list(self.args), "cwd": str(self.directory),
            "python": [str(self.python)], "console": "internalConsole", "redirectOutput": True,
            "justMyCode": True, "subProcess": False,
            "env": {"PYTHONUNBUFFERED": "1"},
        }


def default_python(setup: PythonSetup) -> Path | None:
    """The interpreter the program runs with: the configured (or the folder's) one, else ``python3``."""
    found = setup.python or shutil.which("python3") or shutil.which("python")
    return Path(found) if found else None


def script_target(python: Path, program: Path, args: list[str] | tuple[str, ...] = (), cwd: Path | None = None) -> Target:
    return Target(python=python, program=program, args=tuple(args), cwd=cwd)


def odoo_target(setup: PythonSetup, database: str, *, config: Path | None = None,
                args: list[str] | tuple[str, ...] = (), cwd: Path | None = None) -> Target:
    """An Odoo server of the Community checkout on ``database`` alone (``-d`` and a ``--db-filter`` that
    matches only it), with the custom and Enterprise addons before Community's. Raises ValueError with
    what is missing or not allowed."""
    python = setup.python
    if python is None:
        raise ValueError(_("Choose the Python interpreter of Odoo first (Options > Python and Odoo)."))
    if setup.community is None or not (setup.community / "odoo-bin").is_file():
        raise ValueError(_("Choose the Odoo Community checkout (the folder with odoo-bin) in Options > Python "
                           "and Odoo."))
    database = database.strip()
    if not database:
        raise ValueError(_("Name the development database: Turbodoo never chooses one."))
    if not _DATABASE.match(database):
        raise ValueError(_("{name} is not a database name.").format(name=database))
    for arg in args:
        if arg.split("=", 1)[0] in _SECRET_OPTIONS:
            raise ValueError(_("Put the database password in the configuration file or in ~/.pgpass, not on the "
                               "command line."))
        if arg.split("=", 1)[0] in ("-d", "--database", "--db-filter"):
            raise ValueError(_("The database goes in its own field."))
    if config is not None and not config.is_file():
        raise ValueError(_("{path} is not a file.").format(path=config))
    addons = [str(root) for root in setup.addon_roots() if root != setup.community / "odoo" / "addons"]
    argv = [*(["-c", str(config)] if config is not None else []),
            f"--addons-path={','.join(addons)}", "-d", database, f"--db-filter=^{re.escape(database)}$",
            *args]
    return Target(python=python, program=setup.community / "odoo-bin", args=tuple(argv),
                  cwd=cwd or setup.community, database=database, odoo=True)


def odoo_warnings(target: Target) -> list[str]:
    """What the user should know before this Odoo server starts."""
    warnings = []
    args = list(target.args)
    if "-c" not in args:
        rc = os.environ.get("ODOO_RC") or str(Path.home() / ".odoorc")
        if Path(rc).is_file():
            warnings.append(_("Odoo also reads {path}: its settings apply.").format(path=rc))
    for i, arg in enumerate(args):
        if arg.startswith("--db_host="):
            host = arg.split("=", 1)[1]
        elif arg == "--db_host" and i + 1 < len(args):
            host = args[i + 1]
        else:
            continue
        if host not in ("localhost", "127.0.0.1", "::1"):
            warnings.append(_("--db_host {host} is not this computer.").format(host=host))
    return warnings


def find_adapter() -> list[str] | None:
    """The command of debugpy's adapter: from the environment Turbodoo runs in."""
    if importlib.util.find_spec("debugpy") is None:
        return None
    return [sys.executable, "-m", "debugpy.adapter"]


def same_file(a: Path | None, b: Path | None) -> bool:
    if a is None or b is None:
        return False
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


class DebugSession:
    """One debugged run of a ``Target``.

    ``state``: ``new``, ``starting``, ``running``, ``stopped`` (at a breakpoint or a step), ``ended``."""

    def __init__(self, target: Target, *, on_change: Callable[[str], None] | None = None,
                 adapter: list[str] | None = None) -> None:
        self.target = target
        self.adapter = adapter or find_adapter()
        self.on_change = on_change or (lambda _kind: None)
        self.state = "new"
        self.thread_id: int | None = None
        self.reason = ""  # why it stopped: breakpoint, step, exception...
        self.description = ""  # the exception's text, when one stopped it
        self.location: Location | None = None
        self.exit_code: int | None = None
        self.pid: int | None = None  # the debugged program's
        self.output: list[tuple[str, str]] = []  # (category, line): stdout, stderr, console
        self.breakpoints: dict[Path, list[int]] = {}  # file -> lines where the adapter put them
        self._partial: dict[str, str] = {}  # per category, a line not ended yet
        self._proc: asyncio.subprocess.Process | None = None
        self._framer = Framer()
        self._seq = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._initialized: asyncio.Future | None = None
        self._tasks: list[asyncio.Task] = []
        self._exited = False
        self._closing = False  # stop() under way
        self.reset = False  # ended by stop() (program reset), not by itself
        self.closed = asyncio.Event()

    @property
    def running(self) -> bool:
        return self.state in ("starting", "running", "stopped")

    @property
    def paused(self) -> bool:
        return self.state == "stopped"

    # ------------------------------------------------------------ protocol
    async def request(self, command: str, arguments: dict | None = None, timeout: float = REPLY_TIMEOUT) -> dict:
        """Send a request and wait for its answer's body; DebugError when it failed or took too long."""
        future = self._send(command, arguments)
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            raise DebugError(_("The debugger did not answer {command} in {seconds:.0f}s").format(
                command=command, seconds=timeout)) from None

    def _send(self, command: str, arguments: dict | None = None) -> asyncio.Future:
        proc = self._proc
        future = asyncio.get_running_loop().create_future()
        if proc is None or proc.stdin is None or proc.returncode is not None or proc.stdin.is_closing():
            future.set_exception(DebugError(_("The debugger is not running")))
            return future
        self._seq += 1
        self._pending[self._seq] = future
        message = {"seq": self._seq, "type": "request", "command": command}
        if arguments is not None:
            message["arguments"] = arguments
        proc.stdin.write(encode(message))
        return future

    async def _read(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while chunk := await self._proc.stdout.read(65536):
                for message in self._framer.feed(chunk):
                    self._dispatch(message)
        except (ProtocolError, OSError) as exc:
            self._add_output("console", f"[debugger] {exc}\n")
        finally:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(DebugError(_("The debugger ended")))
            self._pending.clear()
            if self._initialized is not None and not self._initialized.done():
                self._initialized.set_exception(DebugError(_("The debugger ended")))
            if self.state != "ended":
                self._ended()

    async def _drain_errors(self) -> None:
        """What the adapter itself writes to stderr (it fails to start, for one) goes to the output."""
        assert self._proc is not None and self._proc.stderr is not None
        while line := await self._proc.stderr.readline():
            self._add_output("stderr", "[debugpy] " + line.decode("utf-8", "replace"))

    def _dispatch(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "response":
            future = self._pending.pop(message.get("request_seq", -1), None)
            if future is not None and not future.done():
                if message.get("success"):
                    future.set_result(message.get("body") or {})
                else:
                    text = message.get("message") or _("{command} failed").format(command=message.get("command"))
                    detail = ((message.get("body") or {}).get("error") or {}).get("format")
                    future.set_exception(DebugError(detail or text))
        elif kind == "event":
            self._event(message.get("event", ""), message.get("body") or {})
        elif kind == "request":  # a reverse request (runInTerminal, startDebugging): not used, say so
            self._reply_unsupported(message)

    def _reply_unsupported(self, message: dict) -> None:
        proc = self._proc
        if proc is not None and proc.stdin is not None and not proc.stdin.is_closing():
            self._seq += 1
            proc.stdin.write(encode({"seq": self._seq, "type": "response", "request_seq": message.get("seq"),
                                     "command": message.get("command"), "success": False,
                                     "message": "not supported by Turbodoo"}))

    def _event(self, event: str, body: dict) -> None:
        if event == "initialized" and self._initialized is not None and not self._initialized.done():
            self._initialized.set_result(None)
        elif event == "output":
            category = body.get("category", "console")
            if category != "telemetry":
                self._add_output(category, body.get("output", ""))
        elif event == "process":
            self.pid = body.get("systemProcessId")
            if self.pid:
                _debuggees.add(self.pid)
        elif event == "stopped":
            self.state = "stopped"
            self.thread_id = body.get("threadId", self.thread_id)
            self.reason = body.get("reason", "")
            self.description = body.get("text") or body.get("description") or ""
            self.location = None
            self.on_change("stopped")
        elif event == "continued":
            if self.state == "stopped":
                self.state = "running"
                self.location = None
                self.on_change("continued")
        elif event == "exited":
            self.exit_code = body.get("exitCode")
            self._exited = True
            _debuggees.discard(self.pid or 0)
        elif event == "terminated":
            self._ended()
            if not self._closing:  # the program is over: the adapter has nothing more to do
                self._closing = True
                asyncio.get_running_loop().create_task(self.stop())

    def _add_output(self, category: str, text: str) -> None:
        category = "stderr" if category == "stderr" else "stdout" if category == "stdout" else "console"
        text = self._partial.pop(category, "") + text
        *lines, rest = text.split("\n")
        if rest:
            self._partial[category] = rest
        if not lines:
            return
        self.output.extend((category, line.rstrip("\r")) for line in lines)
        del self.output[:-OUTPUT_LINES]
        self.on_change("output")

    def _ended(self) -> None:
        if self.state == "ended":
            return
        for category, rest in list(self._partial.items()):
            self.output.append((category, rest))
        self._partial.clear()
        self.state = "ended"
        self.location = None
        self.on_change("ended")

    # ------------------------------------------------------------ start
    async def start(self, breakpoints: dict[Path, set[int]] | None = None, *, stop_on_entry: bool = False) -> None:
        """Start the adapter and the program, give it the breakpoints, let it run (or stop it on its first
        line)."""
        if self.adapter is None:
            raise DebugError(INSTALL)
        target = self.target
        if not target.program.is_file():
            raise DebugError(_("{path} is not a file.").format(path=target.program))
        if not target.python.is_file():
            raise DebugError(_("The interpreter {path} was not found.").format(path=target.python))
        self.state = "starting"
        loop = asyncio.get_running_loop()
        self._initialized = loop.create_future()
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "GIT_TERMINAL_PROMPT": "0"}
        try:
            # A session of its own, without the terminal: debugpy's launcher would otherwise make the program
            # the terminal's foreground process group (for an editor's terminal panel), and Turbodoo, which
            # draws on that terminal, would be stopped (SIGTTIN) at its next key. Without a terminal the
            # program reads nothing from it either: it never prompts there.
            self._proc = children.track(await asyncio.create_subprocess_exec(
                *self.adapter, cwd=str(target.directory), env=env, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                start_new_session=sys.platform != "win32", **children.options()))
        except OSError as exc:
            self.state = "ended"
            raise DebugError(_("The debugger could not start: {error}").format(error=exc)) from exc
        self._tasks = [asyncio.create_task(self._read()), asyncio.create_task(self._drain_errors())]
        try:
            await self.request("initialize", {
                "clientID": "turbodoo", "clientName": "Turbodoo", "adapterID": "debugpy", "locale": "en",
                "linesStartAt1": True, "columnsStartAt1": True, "pathFormat": "path",
                "supportsVariableType": True, "supportsRunInTerminalRequest": False,
            })
            launched = self._send("launch", target.launch(stop_on_entry=stop_on_entry))  # answered once the configuration is done
            await asyncio.wait_for(self._initialized, START_TIMEOUT)
            for path, lines in (breakpoints or {}).items():
                await self.set_breakpoints(path, lines)
            await self.request("setExceptionBreakpoints", {"filters": ["uncaught"]})
            await self.request("configurationDone")
            await asyncio.wait_for(launched, START_TIMEOUT)
        except (DebugError, asyncio.TimeoutError) as exc:
            await self.stop()
            if isinstance(exc, asyncio.TimeoutError):
                raise DebugError(_("The program did not start in {seconds:.0f}s").format(seconds=START_TIMEOUT)) from None
            raise
        if self.state == "starting":
            self.state = "running"
            self.on_change("running")

    # ------------------------------------------------------------ breakpoints
    async def set_breakpoints(self, path: Path, lines: set[int] | list[int]) -> list[int]:
        """The breakpoints of ``path`` (1-based lines) are these; the lines the adapter put them on."""
        body = await self.request("setBreakpoints", {
            "source": {"path": str(path)}, "breakpoints": [{"line": n} for n in sorted(lines)]})
        found = [b.get("line", 0) for b in body.get("breakpoints", []) if b.get("verified", True)]
        if found:
            self.breakpoints[path] = found
        else:
            self.breakpoints.pop(path, None)
        return found

    # ------------------------------------------------------------ stepping
    async def resume(self, how: str) -> None:
        """``continue``, ``next`` (step over), ``stepIn`` or ``stepOut`` the stopped thread."""
        if not self.paused or self.thread_id is None:
            raise DebugError(_("The program is not stopped"))
        self.state = "running"
        self.location = None
        self.on_change("continued")
        try:
            await self.request(how, {"threadId": self.thread_id})
        except DebugError:
            if self.state == "running":
                self.state = "stopped"
            raise

    async def pause(self) -> None:
        if self.state == "running":
            await self.request("pause", {"threadId": self.thread_id or 0})

    # ------------------------------------------------------------ inspection
    async def stack(self, levels: int = 100) -> list[Frame]:
        if self.thread_id is None:
            return []
        body = await self.request("stackTrace", {"threadId": self.thread_id, "startFrame": 0, "levels": levels})
        frames = []
        for f in body.get("stackFrames", []):
            path = (f.get("source") or {}).get("path")
            frames.append(Frame(f.get("id", 0), f.get("name", "?"),
                                Location(Path(path) if path else None, f.get("line", 0))))
        if frames and self.location is None:
            self.location = frames[0].location
        return frames

    async def scopes(self, frame_id: int) -> list[Variable]:
        body = await self.request("scopes", {"frameId": frame_id})
        return [Variable(s.get("name", "?"), "", "", s.get("variablesReference", 0)) for s in body.get("scopes", [])]

    async def variables(self, reference: int) -> list[Variable]:
        body = await self.request("variables", {"variablesReference": reference})
        return [Variable(v.get("name", "?"), v.get("value", ""), v.get("type", ""), v.get("variablesReference", 0))
                for v in body.get("variables", [])]

    async def evaluate(self, expression: str, frame_id: int | None) -> Variable:
        arguments = {"expression": expression, "context": "watch"}
        if frame_id is not None:
            arguments["frameId"] = frame_id
        body = await self.request("evaluate", arguments)
        return Variable(expression, body.get("result", ""), body.get("type", ""), body.get("variablesReference", 0))

    # ------------------------------------------------------------ stop
    async def stop(self) -> None:
        """Program reset: end the program and the adapter, whatever they are doing."""
        if self.state != "ended":
            self.reset = True
        self._closing = True
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                await self.request("disconnect", {"terminateDebuggee": True}, timeout=3.0)
            except DebugError:
                pass
        await self._shutdown()

    async def _shutdown(self, wait: float = 2.0) -> None:
        proc = self._proc
        if proc is not None:
            if proc.stdin is not None and not proc.stdin.is_closing():
                proc.stdin.close()
            if proc.returncode is None:
                try:
                    await asyncio.wait_for(proc.wait(), wait)
                except asyncio.TimeoutError:
                    children.kill(proc)
                    await proc.wait()
        if self.pid is not None and not self._exited:
            _kill_pid(self.pid)  # the adapter did not end the program: it goes now
        _debuggees.discard(self.pid or 0)
        for task in self._tasks:
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks = []
        self._ended()
        self.closed.set()


def _kill_pid(pid: int) -> None:
    """End the debugged program when it still runs (the adapter normally ends it first); on POSIX its whole
    process group (debugpy starts it as the leader of one), the processes it started included."""
    try:
        if sys.platform == "win32":
            os.kill(pid, signal.SIGTERM)  # TerminateProcess
        elif os.getpgid(pid) == pid:
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


@atexit.register
def _kill_debuggees() -> None:
    """Turbodoo ends (even on an error): no debugged program outlives it (the adapter is a tracked child)."""
    for pid in list(_debuggees):
        _kill_pid(pid)
    _debuggees.clear()
