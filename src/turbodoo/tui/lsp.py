# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/lsp.py (LspMixin: _lsp_init, lsp_ensure, lsp_stop_all,
# lsp_changed, lsp_sync, lsp_saved, lsp_closed, _lsp_diagnostics, _lsp_progress_changed, _lsp_message,
# lsp_complete, _lsp_completion, lsp_signature_changed, _lsp_signature, lsp_document, _lsp_document,
# lsp_hover, lsp_definition, lsp_status; signature_layout, completion_result; ServersDialog),
# ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: one Python server (basedpyright or pyright) for the open folder instead of a server per language;
# PythonSetupDialog (the interpreter and the Odoo source roots) instead of the choice of a server; adds Find
# references, the Problems window and Go back; the hover shows in a box under the cursor.
"""Python intelligence in the IDE: the language server, its documents and its answers.

``LspMixin`` is part of the app. The server starts when the first Python file
opens (the status line says so) and learns about every change; its
diagnostics are underlined in the editor and listed in the Problems window,
its completions fill the completion list, Ctrl+F1 shows its hover, F12 (or
Ctrl+click) goes to a definition, Shift+F12 lists the references and Alt+Left
goes back to where the jump started.

``PythonSetupDialog`` is Options > Python and Odoo: the interpreter (or its
virtual environment) and the source roots: Odoo Community, Enterprise, the
custom addon folders. They hold for this session; the command line gives
them too (``turbodoo --python … --odoo … --enterprise … --addons …``).
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path

from lsprotocol import types
from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from turboframe.ui.windows import LocationsWindow, MessageItem

from turbodoo.core.lsp import clean_hover, from_snippet, plain_markup, to_offset
from turbodoo.i18n import _, ngettext
from turbodoo.services import lsp
from turbodoo.services.lsp import LspSession, PythonSetup, diagnostics_in
from turbodoo.tui import frontend
from turbodoo.tui.completion import CARET, Completion, CompletionResult, InfoPopup, signature_lines
from turbodoo.tui.dialogs import _Dialog, browse_into, information, shown_path

(CM_LSP_DEFINITION, CM_LSP_REFERENCES, CM_LSP_HOVER, CM_LSP_BACK, CM_LSP_PROBLEMS, CM_LSP_SETUP,
 CM_LSP_RESTART) = (Command.USER + n for n in range(201, 208))
LSP_COMMANDS = {CM_LSP_DEFINITION, CM_LSP_REFERENCES, CM_LSP_HOVER, CM_LSP_BACK, CM_LSP_PROBLEMS, CM_LSP_SETUP,
                CM_LSP_RESTART}
CM_BROWSE_PATH = Command.USER + 210

KIND = {k.value: k.name.lower() for k in types.CompletionItemKind}
_NAME = re.compile(r"[A-Za-z0-9_]*$")  # what a completion replaces: the name before the cursor
_WORD = re.compile(r"\w*$")
BACK_DEPTH = 50  # places Go back remembers


@dataclass(frozen=True)
class Place:
    path: Path
    row: int
    column: int


class ReferencesWindow(LocationsWindow):
    """Where a symbol is used, one row per place: Enter goes there (Alt+Left comes back)."""

    EMPTY = _("(no references)")
    HINT = _("Enter go to the place · Alt+Left back")

    def __init__(self, number: int = 0) -> None:
        super().__init__(_("References"), number=number)

    def activate(self, index: int) -> None:
        self.app.remember_place()  # type: ignore[attr-defined]
        super().activate(index)


class ProblemsWindow(LocationsWindow):
    """The language server's errors and warnings in the open Python files."""

    EMPTY = _("(no problems in the open files)")
    HINT = _("Enter go to the problem")

    def __init__(self, number: int = 0) -> None:
        super().__init__(_("Problems"), number=number)


def split_paths(text: str) -> tuple[Path, ...]:
    """Folders typed on one line: separated by ``;`` (or the system's path separator)."""
    parts = re.split(r"[;\n]" if os.pathsep == ";" else rf"[;\n{re.escape(os.pathsep)}]", text)
    return tuple(Path(p.strip()).expanduser() for p in parts if p.strip())


def _lf_offset(text: str, line: int, character: int) -> int:
    """A protocol position as an offset into ``text`` with ``\\n`` newlines (what goto_location takes)."""
    return to_offset(text.replace("\r\n", "\n").replace("\r", "\n"), line, character)


def reference_items(root: Path | None, found: list[lsp.Location], texts: dict[Path, str]) -> list[MessageItem]:
    """The heading, then a row per place: ``path:line: the line's text``."""
    count = len(found)
    files = len({place.path for place in found})
    rows = [MessageItem(ngettext("{n} reference", "{n} references", count).format(n=count) + " · "
                        + ngettext("{n} file", "{n} files", files).format(n=files))]
    for place in sorted(found, key=lambda p: (str(p.path), p.line, p.character)):
        text = texts.get(place.path, "")
        lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        source = lines[place.line].strip() if place.line < len(lines) else ""
        shown = place.path
        if root is not None:
            try:
                shown = place.path.relative_to(root)
            except ValueError:
                shown = Path(shown_path(place.path))
        start = _lf_offset(text, place.line, place.character)
        end = _lf_offset(text, place.end_line, place.end_character) if place.end_line == place.line else start
        rows.append(MessageItem(f"{shown.as_posix()}:{place.line + 1}: {source}", place.path, start, end))
    return rows


class LspMixin:
    """The Python language server (mixed into the Turbodoo app)."""

    def _lsp_init(self, setup: PythonSetup | None = None) -> None:
        self.python_setup = setup or PythonSetup()
        self._lsp: LspSession | None = None
        self._lsp_starting: asyncio.Future | None = None
        self._lsp_pending: LspSession | None = None  # the session being started, stopped if Turbodoo exits meanwhile
        self._lsp_failed: str | None = None
        self._lsp_timers: dict[int, object] = {}
        self._lsp_completion_gen: dict[int, int] = {}
        self._lsp_signature_gen: dict[int, int] = {}
        self._lsp_doc_gen: dict[int, int] = {}
        self._lsp_docs: dict[int, list[str]] = {}  # id(server item) -> its documentation, laid out
        self._lsp_progress: dict[str, int] = {}  # progress token -> status line busy token
        self._lsp_warned = False
        self.back_places: list[Place] = []

    # ------------------------------------------------------------ which server
    def effective_setup(self) -> PythonSetup:
        """The configured setup; without an interpreter, the open folder's virtual environment."""
        setup = self.python_setup
        if setup.interpreter is None:
            guessed = lsp.guess_interpreter(self.folder)  # type: ignore[attr-defined]
            if guessed is not None:
                setup = PythonSetup(guessed, setup.community, setup.enterprise, setup.addons)
        return setup

    def lsp_server(self) -> tuple[lsp.ServerSpec, list[str]] | None:
        return lsp.find_server(self.effective_setup().python)

    def lsp_session(self) -> LspSession | None:
        session = self._lsp
        return session if session is not None and session.running else None

    async def lsp_ensure(self) -> LspSession | None:
        """The running session, started if needed (None: no server, or it failed)."""
        session = self.lsp_session()
        if session is not None:
            return session
        if self._lsp_failed is not None or self.folder is None or getattr(self, "exiting", False):  # type: ignore[attr-defined]
            return None  # exiting: a change still on its way must not start a server again
        if self._lsp_starting is not None:
            return await asyncio.shield(self._lsp_starting)
        found = self.lsp_server()
        if found is None:
            self._lsp_failed = lsp.INSTALL
            if not self._lsp_warned:
                self._lsp_warned = True
                self.notify(_("No Python language server: Options > Python and Odoo says how to install one"),
                            severity="warning", timeout=6)  # type: ignore[attr-defined]
            self.update_status()  # type: ignore[attr-defined]
            return None
        server, command = found
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._lsp_starting = future
        session = LspSession(server, command, self.folder, self.effective_setup(),  # type: ignore[attr-defined]
                             on_diagnostics=self._lsp_diagnostics, on_message=self._lsp_message,
                             on_progress=self._lsp_progress_changed)
        self._lsp_pending = session
        with self.busy(_("Starting {name}...").format(name=server.name)):  # type: ignore[attr-defined]
            ok = await session.start()
        self._lsp_starting = None
        if self._lsp_pending is not session:  # stopped while it started (the folder changed, Turbodoo exits)
            await session.stop()
            future.set_result(None)
            return None
        self._lsp_pending = None
        if ok:
            self._lsp = session
            self.notify(_("{name} is ready").format(name=server.name), timeout=2)  # type: ignore[attr-defined]
        else:
            self._lsp_failed = session.failed or _("it did not start")
            self.notify(_("Language server: {why}").format(why=self._lsp_failed), severity="warning",
                        timeout=6)  # type: ignore[attr-defined]
            session = None
        future.set_result(session)
        if session is not None:
            for window in self.editors():  # type: ignore[attr-defined]
                if window.editor.language == "python":
                    session.open(window.path, window.editor.text)
        self.update_status()  # type: ignore[attr-defined]
        return session

    async def lsp_stop(self) -> None:
        """Stop the server (the folder changed, the setup changed, Turbodoo exits)."""
        for token in list(self._lsp_progress):
            self._lsp_progress_changed(token, None)
        session, self._lsp = self._lsp, None
        pending, self._lsp_pending = self._lsp_pending, None
        if pending is not None:  # still starting: its start ends now, and lsp_ensure discards it
            await pending.stop()
        self._lsp_failed = None
        self._lsp_warned = False
        for window in self.editors():  # type: ignore[attr-defined]
            window.editor.set_diagnostics([])
        if session is not None:
            await session.stop()

    async def lsp_restart(self) -> None:
        await self.lsp_stop()
        for window in self.editors():  # type: ignore[attr-defined]
            if window.editor.language == "python":
                self.lsp_changed(window)
        self.update_status()  # type: ignore[attr-defined]

    # ------------------------------------------------------------ documents
    def lsp_changed(self, window) -> None:
        """The editor's text changed (or it opened): tell the server soon."""
        if window.editor.language != "python":
            return
        timer = self._lsp_timers.pop(id(window), None)
        if timer is not None:
            timer.stop()  # type: ignore[attr-defined]
        self._lsp_timers[id(window)] = self.set_timer(0.25, lambda: self.lsp_sync(window))  # type: ignore[attr-defined]

    @work(group="lsp-sync")
    async def lsp_sync(self, window) -> None:
        self._lsp_timers.pop(id(window), None)
        if not window.is_attached:
            return
        session = await self.lsp_ensure()
        if session is not None:
            session.open(window.path, window.editor.text)

    def lsp_saved(self, path: Path) -> None:
        session = self.lsp_session()
        if session is not None:
            session.save(path)

    def lsp_closed(self, path: Path) -> None:
        session = self.lsp_session()
        if session is not None:
            session.close(path)
        self._refresh_problems()

    def _lsp_diagnostics(self, path: Path, items: list[types.Diagnostic]) -> None:
        window = self.editor_for(path)  # type: ignore[attr-defined]
        if window is None:
            return
        session = self._lsp
        text = session.texts.get(path, window.editor.text) if session else window.editor.text
        if text != window.editor.text:
            return  # about an older text: the server will publish again
        window.editor.set_diagnostics(diagnostics_in(text, items, session.server.name if session else "server"))
        self._refresh_problems()
        self.update_status()  # type: ignore[attr-defined]

    def _lsp_progress_changed(self, token: str, title: str | None, percentage: int | None = None) -> None:
        """The server works on its own (indexing): the status line's spinner says so."""
        status = self.status_line  # type: ignore[attr-defined]
        if not hasattr(status, "start_busy"):
            return
        name = self._lsp.server.name if self._lsp is not None else "server"
        if title is not None:
            label = f"{name}: {title}..." + (f" {percentage}%" if percentage is not None else "")
            if token in self._lsp_progress:
                status.relabel_busy(self._lsp_progress[token], label)
            else:
                self._lsp_progress[token] = status.start_busy(label)
        elif token in self._lsp_progress:
            status.stop_busy(self._lsp_progress.pop(token))

    def _lsp_message(self, message: str) -> None:
        self.notify(message, severity="warning", timeout=4)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ completion
    def lsp_complete(self, view, explicit: bool) -> None:
        """Ask the server for completions at the cursor of ``view``; shown when they come."""
        text = view.text
        offset = view._caret_index()
        if offset is None or view.path is None:
            view.hide_completion()
            return
        session = self.lsp_session()
        before = text[max(0, offset - 1):offset]
        prefix = _NAME.search(text[:offset]).group(0)  # type: ignore[union-attr]
        trigger = before if before == "." and (session is None or "." in session.trigger_characters) else None
        if not explicit and not trigger and not re.fullmatch(r"[A-Za-z_]\w*", prefix):
            view.hide_completion()
            return
        line = text[text.rfind("\n", 0, offset) + 1:offset]
        if not explicit and (line.lstrip().startswith("#") or line.count('"') % 2 or line.count("'") % 2):
            view.hide_completion()  # in a comment or a string: no names to complete there
            return
        gen = self._lsp_completion_gen[id(view)] = self._lsp_completion_gen.get(id(view), 0) + 1
        self._lsp_completion(view, text, offset, prefix, trigger, explicit, gen)

    @work(group="lsp-completion")
    async def _lsp_completion(self, view, text: str, offset: int, prefix: str, trigger: str | None, explicit: bool,
                              gen: int) -> None:
        session = await self.lsp_ensure()
        path = view.path
        if session is None or path is None:
            if explicit and session is None:
                self.notify(self.lsp_status(), timeout=3)  # type: ignore[attr-defined]
            return
        session.open(path, text)  # the text the cursor is in
        items, _incomplete = await session.completion(path, offset, trigger)
        if self._lsp_completion_gen.get(id(view)) != gen or view.text != text or view._caret_index() != offset:
            return  # typed meanwhile: a newer question is on its way
        view.show_completion(completion_result(text, offset, prefix, items), explicit)

    # ------------------------------------------------------------ signature, documentation
    def lsp_signature_changed(self, view) -> None:
        """Typed in a call (``(`` or ``,``), or moved while its signature shows: ask again."""
        session = self.lsp_session()
        offset = view._caret_index()
        if session is None or view.path is None or offset is None:
            view.hide_signature()
            return
        before = view.text[max(0, offset - 1):offset]
        if not view.signature_shown and before not in [c for c in session.signature_characters if c in "(,"]:
            return
        gen = self._lsp_signature_gen[id(view)] = self._lsp_signature_gen.get(id(view), 0) + 1
        self._lsp_signature(view, session, view.text, offset, gen)

    @work(group="lsp-signature")
    async def _lsp_signature(self, view, session: LspSession, text: str, offset: int, gen: int) -> None:
        session.open(view.path, text)
        found = await session.signature(view.path, offset)
        if self._lsp_signature_gen.get(id(view)) != gen or view.text != text or view._caret_index() != offset:
            return
        laid = signature_layout(found, max(30, min(100, self.screen.size.width - 8)))  # type: ignore[attr-defined]
        if laid is None:
            view.hide_signature()
        else:
            view.show_signature(*laid)

    def lsp_document(self, view, item: Completion) -> None:
        """The documentation of the selected completion, beside the list."""
        laid = self._lsp_docs.get(id(item.data))
        if laid is not None:
            view.show_doc(laid)
            return
        view.hide_doc()
        gen = self._lsp_doc_gen[id(view)] = self._lsp_doc_gen.get(id(view), 0) + 1
        self._lsp_document(view, item, gen)

    @work(group="lsp-doc")
    async def _lsp_document(self, view, item: Completion, gen: int) -> None:
        await asyncio.sleep(0.15)  # scrolling through the list: only where it stops
        session = self.lsp_session()
        if session is None or self._lsp_doc_gen.get(id(view)) != gen:
            return
        resolved = await session.resolve(item.data)  # type: ignore[arg-type]
        text = clean_hover(plain_markup(resolved.documentation))
        if resolved.detail and resolved.detail != item.label:
            text = f"{resolved.detail}\n\n{text}" if text else resolved.detail
        laid = InfoPopup.wrap(text, 60, 12) if text else []
        if len(self._lsp_docs) > 500:
            self._lsp_docs.clear()
        self._lsp_docs[id(item.data)] = laid
        selected = view._popup.selected if view._popup is not None and view.completing else None
        if self._lsp_doc_gen.get(id(view)) == gen and selected is item:
            view.show_doc(laid)

    # ------------------------------------------------------------ hover, definition, references
    async def _asked(self, window):
        """The session and the cursor's offset, the server up to date with the text (None: no server)."""
        if window is None or window.editor.language != "python":
            return None, 0
        session = await self.lsp_ensure()
        if session is None:
            await self.run_dialog(information(_("Python"), self.lsp_status()))  # type: ignore[attr-defined]
            return None, 0
        session.open(window.path, window.editor.text)
        ed = window.editor
        return session, ed.document.get_index_from_location(ed.selection.end)

    async def lsp_hover(self, window) -> None:
        """Ctrl+F1: what the server knows about the name under the cursor, in a box under it."""
        session, offset = await self._asked(window)
        if session is None:
            return
        with self.busy(_("Asking {name}...").format(name=session.server.name)):  # type: ignore[attr-defined]
            hover = await session.hover(window.path, offset)
        text = clean_hover(plain_markup(hover.contents) if hover else "")
        if not text:
            word = _WORD.search(window.editor.text[:offset]).group(0)  # type: ignore[union-attr]
            self.notify(_("{name} knows nothing about {this}").format(name=session.server.name,
                                                                       this=word or _("this")), timeout=2)  # type: ignore[attr-defined]
            return
        width = max(30, min(80, self.screen.size.width - 8))  # type: ignore[attr-defined]
        window.editor.show_hover(InfoPopup.wrap(text, width, 16))

    def lsp_go_to_definition(self, view) -> None:
        """Ctrl+click in an editor: as F12."""
        window = next((w for w in self.editors() if w.editor is view), None)  # type: ignore[attr-defined]
        if window is not None:
            self.run_command(CM_LSP_DEFINITION, window)  # type: ignore[attr-defined]

    async def lsp_definition(self, window) -> None:
        """F12 on a name: where the server says it is defined (Alt+Left comes back). In XML, JavaScript and a
        manifest's file lists, Odoo's own references come first (turbodoo.tui.frontend)."""
        if await frontend.go_to_reference(self, window):
            return
        session, offset = await self._asked(window)
        if session is None:
            return
        with self.busy(_("Asking {name}...").format(name=session.server.name)):  # type: ignore[attr-defined]
            found = await session.definition(window.path, offset)
        if not found:
            self.notify(_("{name} does not know where this is defined").format(name=session.server.name),
                        timeout=3)  # type: ignore[attr-defined]
            return
        place = found[0]
        self.remember_place(window)
        target = await self.open_file(place.path)  # type: ignore[attr-defined]
        if target is None:
            return
        text = target.editor.text
        start = to_offset(text, place.line, place.character)
        end = to_offset(text, place.end_line, place.end_character) if place.end_line == place.line else start
        self.select_in(target, start, end)  # type: ignore[attr-defined]

    async def lsp_references(self, window) -> None:
        """Shift+F12: every use of the name under the cursor, in the References window."""
        session, offset = await self._asked(window)
        if session is None:
            return
        with self.busy(_("Looking for references...")):  # type: ignore[attr-defined]
            found = await session.references(window.path, offset)
        if found is None:
            await self.run_dialog(information(_("References"), _("{name} did not answer in time").format(
                name=session.server.name)))  # type: ignore[attr-defined]
            return
        texts = await asyncio.to_thread(self._texts_of, {place.path for place in found})
        results = next((w for w in self.windows() if isinstance(w, ReferencesWindow)), None)  # type: ignore[attr-defined]
        if results is None:
            results = ReferencesWindow(number=self.free_number())  # type: ignore[attr-defined]
            self.open_results_window(results)  # type: ignore[attr-defined]
        results.show(reference_items(self.folder, found, texts))  # type: ignore[attr-defined]
        self.raise_window(results)  # type: ignore[attr-defined]
        self.call_after_refresh(results.list.focus)  # type: ignore[attr-defined]

    def _texts_of(self, paths: set[Path]) -> dict[Path, str]:
        texts: dict[Path, str] = {}
        for path in paths:
            window = self.editor_for(path)  # type: ignore[attr-defined]
            if window is not None:
                texts[path] = window.editor.text
                continue
            try:
                texts[path] = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                texts[path] = ""
        return texts

    # ------------------------------------------------------------ going back
    def remember_place(self, window=None) -> None:
        """Where the cursor is, for Go back (Alt+Left)."""
        window = window or self.active_editor()  # type: ignore[attr-defined]
        if window is None:
            return
        row, column = window.editor.cursor_location
        place = Place(window.path, row, column)
        if not self.back_places or self.back_places[-1] != place:
            self.back_places.append(place)
            del self.back_places[:-BACK_DEPTH]

    async def go_back(self) -> None:
        while self.back_places:
            place = self.back_places.pop()
            window = await self.open_file(place.path)  # type: ignore[attr-defined]
            if window is not None:
                window.editor.go_to(place.row, place.column)
                window.editor.focus()
                return
        self.notify(_("No place to go back to"), timeout=2)  # type: ignore[attr-defined]

    # ------------------------------------------------------------ problems
    def problems_window(self) -> ProblemsWindow | None:
        return next((w for w in self.windows() if isinstance(w, ProblemsWindow)), None)  # type: ignore[attr-defined]

    def problem_items(self) -> list[MessageItem]:
        rows = []
        for window in self.editors():  # type: ignore[attr-defined]
            for d in sorted(window.editor.diagnostics, key=lambda d: d.start):
                text = window.editor.text
                lf = text[:d.start].replace("\r\n", "\n").replace("\r", "\n")
                rows.append(MessageItem(f"{window.display_name}:{d.line + 1}:{d.column + 1}: {d.severity}: "
                                        f"{' '.join(d.message.split())}", window.path, len(lf),
                                        len(lf) + d.end - d.start))
        return rows

    def show_problems(self) -> None:
        window = self.problems_window()
        if window is None:
            window = ProblemsWindow(number=self.free_number())  # type: ignore[attr-defined]
            self.open_results_window(window)  # type: ignore[attr-defined]
        window.show(self.problem_items())
        self.raise_window(window)  # type: ignore[attr-defined]
        self.call_after_refresh(window.list.focus)  # type: ignore[attr-defined]

    def _refresh_problems(self) -> None:
        window = self.problems_window()
        if window is not None:
            window.show(self.problem_items())

    # ------------------------------------------------------------ status, setup
    def lsp_status(self) -> str:
        """For the status line and messages: which server, or why none."""
        if self._lsp_failed is not None:
            return self._lsp_failed
        session = self.lsp_session()
        if session is not None:
            return session.server.name
        if self._lsp_starting is not None:
            return _("starting the language server...")
        found = self.lsp_server()
        return found[0].name if found is not None else lsp.INSTALL

    async def lsp_command(self, command: int, info: object = None) -> None:
        window = info if info is not None and hasattr(info, "editor") else self.active_editor()  # type: ignore[attr-defined]
        if command == CM_LSP_SETUP:
            await self.configure_python()
        elif command == CM_LSP_RESTART:
            await self.lsp_restart()
        elif command == CM_LSP_PROBLEMS:
            self.show_problems()
        elif command == CM_LSP_BACK:
            await self.go_back()
        elif window is None:
            return
        elif command == CM_LSP_DEFINITION:
            await self.lsp_definition(window)
        elif command == CM_LSP_REFERENCES:
            await self.lsp_references(window)
        elif command == CM_LSP_HOVER:
            await self.lsp_hover(window)

    async def configure_python(self) -> None:
        dialog = PythonSetupDialog(self.python_setup, self.folder or Path.cwd(),  # type: ignore[attr-defined]
                                   self.effective_setup(), self.lsp_server())
        if await self.run_dialog(dialog) != Command.OK or dialog.setup is None:  # type: ignore[attr-defined]
            return
        if dialog.setup != self.python_setup:
            self.python_setup = dialog.setup
            self.python_setup_saved(dialog.setup)  # type: ignore[attr-defined]  # the workspace keeps it
            await self.lsp_restart()


def _collapse(raw: str) -> tuple[str, list[int]]:
    """``raw`` with its runs of white space made one space, and where each of its characters went."""
    out: list[str] = []
    where: list[int] = []
    for ch in raw:
        if ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
            where.append(len(out) - 1 if out else 0)
        else:
            where.append(len(out))
            out.append(ch)
    where.append(len(out))
    return "".join(out).strip(), where


def signature_layout(found: types.SignatureHelp | None, width: int):
    """``(lines, mark)`` for the signature box, or None (not in a call)."""
    if found is None or not found.signatures:
        return None
    index = found.active_signature or 0
    sig = found.signatures[index if index < len(found.signatures) else 0]
    label, where = _collapse(sig.label)
    active = sig.active_parameter if sig.active_parameter is not None else found.active_parameter
    start = end = 0
    param_doc = ""
    params = list(sig.parameters or [])
    if active is not None and 0 <= active < len(params):
        param = params[active]
        if isinstance(param.label, str):
            name = " ".join(param.label.split())
            at = label.find("(") + 1  # after the opening parenthesis, and after the parameters before it
            for before in params[:active]:
                if isinstance(before.label, str):
                    found_at = label.find(" ".join(before.label.split()), at)
                    if found_at >= 0:
                        at = found_at + len(" ".join(before.label.split()))
            start = label.find(name, at)
            end = start + len(name) if start >= 0 else 0
            start = max(start, 0)
        else:
            a, b = (max(0, min(len(sig.label), n)) for n in param.label)
            start, end = where[a], where[b]
        param_doc = clean_hover(plain_markup(param.documentation))
        if " ".join(param_doc.split()) in label:
            param_doc = ""  # it only repeats the parameter as the signature shows it
    doc = "\n".join(t for t in (param_doc, clean_hover(plain_markup(sig.documentation))) if t)
    return signature_lines(label, start, end, doc, width)


def completion_result(text: str, offset: int, prefix: str, items: list[types.CompletionItem]) -> CompletionResult:
    """The server's items as the completion list, filtered by what is typed."""
    start = offset - len(prefix)
    key = prefix.lower()
    out: list[tuple[str, Completion]] = []
    for item in items:
        insert = item.insert_text or item.label
        edit = item.text_edit
        if edit is not None:
            insert = edit.new_text
            rng = getattr(edit, "range", None) or getattr(edit, "insert", None)
            if rng is not None:
                edit_start = to_offset(text, rng.start.line, rng.start.character)
                if edit_start < start:  # the server replaces more than the word: keep it
                    insert = insert[start - edit_start:] if text[edit_start:start] == insert[:start - edit_start] else insert
        if item.insert_text_format == types.InsertTextFormat.Snippet:
            insert = from_snippet(insert, CARET)
        name = (item.filter_text or item.insert_text or item.label).lower()
        if key and not name.startswith(key):
            continue
        detail = item.label_details.description if item.label_details and item.label_details.description else ""
        detail = detail or KIND.get(item.kind or 0, "")
        detail = " ".join(detail.split())[:40]
        extra = tuple(
            (to_offset(text, e.range.start.line, e.range.start.character),
             to_offset(text, e.range.end.line, e.range.end.character), e.new_text)
            for e in (item.additional_text_edits or ())
        )
        out.append((item.sort_text or item.label, Completion(item.label, insert, detail, extra=extra, data=item)))
    out.sort(key=lambda pair: pair[0])
    return CompletionResult(start, prefix, [c for _, c in out[:200]], context="lsp")


class PythonSetupDialog(_Dialog):
    """Options > Python and Odoo: the interpreter and the source roots the language server reads."""

    DEFAULT_CSS = """
    PythonSetupDialog { width: 84; }
    PythonSetupDialog InputLine { width: 1fr; }
    PythonSetupDialog .dlg-hint { color: $text-muted; background: $surface; height: auto; margin-top: 1; }
    """

    def __init__(self, setup: PythonSetup, folder: Path, effective: PythonSetup,
                 server: tuple[lsp.ServerSpec, list[str]] | None) -> None:
        super().__init__(title=_("Python and Odoo"))
        self.folder = folder
        self.python = self._line(setup.interpreter)
        self.community = self._line(setup.community)
        self.enterprise = self._line(setup.enterprise)
        self.addons = InputLine(max_len=4096)
        self.addons.data = "; ".join(str(p) for p in setup.addons)
        self.setup: PythonSetup | None = None
        guessed = "" if setup.interpreter is not None or effective.interpreter is None else _(
            " (now: {path})").format(path=shown_path(effective.interpreter))
        self.found = (_("Server: {name} ({path}){guess}").format(name=server[0].name, path=shown_path(Path(server[1][0])),
                                                                guess=guessed)
                      if server is not None else lsp.INSTALL)
        self.styles.height = 14 + len(self.found.splitlines())
        self.browsed: InputLine = self.python  # what Browse fills: the line last in focus
        self.hint = Static(self.found, classes="dlg-hint", markup=False)  # the server, or what is wrong

    @staticmethod
    def _line(value: Path | None) -> InputLine:
        line = InputLine(max_len=1024)
        line.data = str(value) if value is not None else ""
        return line

    def compose_content(self) -> ComposeResult:
        yield Label(_("~P~ython interpreter or virtual environment (empty: the folder's .venv)"), link=self.python)
        yield self.python
        yield Label(_("Odoo ~C~ommunity checkout (the folder with odoo/ and addons/)"), link=self.community)
        yield self.community
        yield Label(_("Odoo ~E~nterprise addons folder"), link=self.enterprise)
        yield self.enterprise
        yield Label(_("Custom ~a~ddon folders, separated by ;"), link=self.addons)
        yield self.addons
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            yield Button(_("~B~rowse..."), CM_BROWSE_PATH, id="browse")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_descendant_focus(self, event) -> None:
        if event.widget in (self.python, self.community, self.enterprise, self.addons):
            self.browsed = event.widget

    def on_command_message(self, message) -> None:
        """Browse: a folder (or the interpreter) for the line last in focus; for the addons, one more."""
        if message.command != CM_BROWSE_PATH:
            return
        message.stop()
        message.prevent_default()
        line = self.browsed
        if line is self.addons:
            self.run_worker(self._add_addons(), exclusive=True)
        else:
            self.run_worker(browse_into(self, line, self._title, "*", self.folder, folders=line is not self.python),
                            exclusive=True)

    async def _add_addons(self) -> None:
        line = InputLine(max_len=1024)
        if await browse_into(self, line, self._title, "*", self.folder, folders=True) and line.data:
            current = [p for p in self.addons.data.split(";") if p.strip()]
            self.addons.data = "; ".join([*(p.strip() for p in current), line.data])
            self.addons._cursor_pos = len(self.addons.data)
            self.addons.refresh()

    def _path(self, line: InputLine) -> Path | None:
        text = line.data.strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return path if path.is_absolute() else (self.folder / path)

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        addons = tuple(p if p.is_absolute() else self.folder / p for p in split_paths(self.addons.data))
        setup = PythonSetup(self._path(self.python), self._path(self.community), self._path(self.enterprise), addons)
        problems = setup.problems()
        if problems:
            self.hint.update("\n".join(problems))
            self.app.bell()
            return False
        self.setup = setup
        return True
