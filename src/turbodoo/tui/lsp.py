# SPDX-License-Identifier: GPL-3.0-or-later
"""Python intelligence in the IDE: the language server, its documents and its answers.

``LspMixin`` is TurboFrame's (``turboframe.ui.lsp``): the server starts when the first Python file opens (the
status line says so) and learns about every change; its diagnostics are drawn in the editor and listed in the
Problems window, its completions fill the completion list, Ctrl+F1 shows its hover, F12 (or Ctrl+click) goes
to a definition, Shift+F12 lists the references and Alt+Left goes back to where the jump started. What is
Turbodoo's own:

- one Python server (basedpyright, or pyright) for the open folder, found in the developer's environment
  (``turbodoo.services.lsp.find_server``), its settings from the ``PythonSetup``;
- the diagnostics that are Odoo idioms a static analyser misreads are left out (``odoo_items``);
- no list opens by itself in a comment or a string;
- F12 in XML, JavaScript and a manifest's file lists follows Odoo's own references first
  (``turbodoo.tui.frontend``);
- the References and Problems windows along the bottom, as Find in files' results.

``PythonSetupDialog`` is Options > Python and Odoo: the interpreter (or its virtual environment) and the source
roots: Odoo Community, Enterprise, the custom addon folders. They hold for this session; the command line gives
them too (``turbodoo --python … --odoo … --enterprise … --addons …``).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from lsprotocol import types
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.constants import Command
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from turboframe.ui import lsp as _tf
from turboframe.ui.lsp import (  # noqa: F401 (the rest of Turbodoo, its tests)
    CM_LSP_BACK,
    CM_LSP_DEFINITION,
    CM_LSP_HOVER,
    CM_LSP_PROBLEMS,
    CM_LSP_REFERENCES,
    CM_LSP_RESTART,
    Place,
    ProblemsWindow,
    ReferencesWindow,
    completion_result,
    reference_items,
    signature_layout,
)

from turbodoo.i18n import _
from turbodoo.services import lsp
from turbodoo.services.lsp import LspSession, PythonSetup
from turbodoo.tui import frontend
from turbodoo.tui.dialogs import _Dialog, browse_into, shown_path

CM_LSP_SETUP = Command.USER + 206  # Options > Python and Odoo (the rest are TurboFrame's)
LSP_COMMANDS = _tf.LSP_COMMANDS | {CM_LSP_SETUP}
CM_BROWSE_PATH = Command.USER + 210


def split_paths(text: str) -> tuple[Path, ...]:
    """Folders typed on one line: separated by ``;`` (or the system's path separator)."""
    parts = re.split(r"[;\n]" if os.pathsep == ";" else rf"[;\n{re.escape(os.pathsep)}]", text)
    return tuple(Path(p.strip()).expanduser() for p in parts if p.strip())


class LspMixin(_tf.LspMixin):
    """The Python language server (mixed into the Turbodoo app): TurboFrame's, with Turbodoo's server."""

    lsp_session_class = LspSession

    def _lsp_init(self, setup: PythonSetup | None = None) -> None:
        self.python_setup = setup or PythonSetup()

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

    def lsp_root(self, editor) -> Path | None:
        return self.folder  # type: ignore[attr-defined]  # the server knows the open folder only

    def lsp_server_for(self, editor) -> tuple[lsp.ServerSpec, list[str]] | None:
        if editor.language != "python" or self.folder is None:  # type: ignore[attr-defined]
            return None
        return self.lsp_server()

    def lsp_make_session(self, server: lsp.ServerSpec, command: list[str], root: Path) -> LspSession:
        name = server.name
        return LspSession(server, command, root, self.effective_setup(),
                          on_diagnostics=lambda path, items: self._lsp_diagnostics(name, path, items),
                          on_message=self._lsp_message,
                          on_progress=lambda token, title, percentage=None: self._lsp_progress_changed(
                              name, token, title, percentage))

    def lsp_no_server_message(self, editor) -> str:
        return _("No Python language server: Options > Python and Odoo says how to install one")

    def lsp_status(self, editor=None) -> str:
        """Which server, or why there is none (how to install one)."""
        status = super().lsp_status(editor)
        if editor is not None and editor.language == "python" and self._server_of(editor) is None:
            return lsp.INSTALL
        return status

    # ------------------------------------------------------------ Turbodoo's ways
    def lsp_wants(self, editor) -> bool:
        """Python files only: OQL's completion and problems are Turbodoo's own (turbodoo.tui.oql)."""
        return super().lsp_wants(editor) and editor.language == "python"

    def lsp_quiet_here(self, editor, line: str) -> bool:
        """In a comment or a string: no names to complete there."""
        return line.lstrip().startswith("#") or bool(line.count('"') % 2) or bool(line.count("'") % 2)

    def lsp_diagnostics_filter(self, text: str, items: list[types.Diagnostic]) -> list[types.Diagnostic]:
        return lsp.odoo_items(text, items)

    def place_lsp_window(self, window) -> None:
        self.open_results_window(window)  # type: ignore[attr-defined]  # along the bottom

    async def lsp_definition(self, window) -> None:
        """F12 on a name: in XML, JavaScript and a manifest's file lists, Odoo's own references come first
        (turbodoo.tui.frontend); else where the server says it is defined."""
        if await frontend.go_to_reference(self, window):
            return
        await super().lsp_definition(window)

    async def lsp_command(self, command: int, info: object = None) -> bool:
        if command == CM_LSP_SETUP:
            await self.configure_python()
            return True
        return await super().lsp_command(command, info)

    async def configure_python(self) -> None:
        dialog = PythonSetupDialog(self.python_setup, self.folder or Path.cwd(),  # type: ignore[attr-defined]
                                   self.effective_setup(), self.lsp_server())
        if await self.run_dialog(dialog) != Command.OK or dialog.setup is None:  # type: ignore[attr-defined]
            return
        if dialog.setup != self.python_setup:
            self.python_setup = dialog.setup
            self.python_setup_saved(dialog.setup)  # type: ignore[attr-defined]  # the workspace keeps it
            await self.lsp_restart()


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
