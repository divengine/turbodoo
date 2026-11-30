# SPDX-License-Identifier: GPL-3.0-or-later
"""The workspace in the interface: which one is open, what it holds, and its Python setup (#10).

- The workspace is the folder with ``.turbodoo/settings.json`` at or above the folder opened (File > Open
  folder), or the one ``turbodoo tui --workspace DIR`` names. Its settings and the user's global settings
  are read by ``turbodoo.services.settings``; a problem in them is shown, never ignored.
- **Instances > Workspace** shows its name, folder, trust, source folders and instances (with the scope
  each one is defined in), and offers to create a workspace in the open folder or to trust it.
- **Options > Python and Odoo** is saved in the workspace's ``python`` section when a workspace is open,
  and read from it when Turbodoo starts without ``--python``/``--odoo``/``--enterprise``/``--addons``.
"""

from __future__ import annotations

from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.constants import Command

from turbodoo.i18n import _
from turbodoo.services import settings as store
from turbodoo.services.lsp import PythonSetup
from turbodoo.tui.dialogs import Dialog, confirm, information

CM_WORKSPACE = Command.USER + 400
CM_WS_CREATE = Command.USER + 401
CM_WS_TRUST = Command.USER + 402
WORKSPACE_COMMANDS = {CM_WORKSPACE}


class WorkspaceDialog(Dialog):
    """Instances > Workspace: the summary of ``turbodoo workspace show``, and what can be done about it."""

    DEFAULT_CSS = """
    WorkspaceDialog { width: 96; height: 30; }
    WorkspaceDialog VerticalScroll { height: 1fr; background: $surface; }
    WorkspaceDialog .ws-text { width: 1fr; height: auto; }
    """

    def __init__(self, lines: list[str], *, can_create: bool, can_trust: bool) -> None:
        super().__init__(title=_("Workspace"))
        self.text = "\n".join(lines)
        self.can_create = can_create
        self.can_trust = can_trust

    def compose_content(self) -> ComposeResult:
        with VerticalScroll():
            yield Static(self.text, classes="ws-text", markup=False)
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            if self.can_create:
                yield Button(_("~C~reate workspace"), CM_WS_CREATE, id="create")
            if self.can_trust:
                yield Button(_("~T~rust..."), CM_WS_TRUST, id="trust")

    def on_command_message(self, message) -> None:
        if message.command in (CM_WS_CREATE, CM_WS_TRUST):
            message.stop()
            message.prevent_default()
            self.end_modal(message.command)


def setup_from(opened: store.Opened) -> PythonSetup | None:
    """The workspace's ``python`` section as the language server's setup (paths resolved), or None."""
    python = opened.workspace_settings.python if opened.workspace_settings is not None else {}
    if not python:
        return None

    def path(key: str) -> Path | None:
        value = python.get(key)
        return opened.resolve(str(value)) if value else None

    return PythonSetup(path("interpreter"), path("odoo"), path("enterprise"),
                       tuple(opened.resolve(p) for p in python.get("addons", ())))  # type: ignore[union-attr]


class WorkspaceMixin:
    """The open workspace (mixed into the app)."""

    def _workspace_init(self, workspace: Path | None, python_given: bool) -> None:
        self.workspace_root: Path | None = workspace  # --workspace DIR: the workspace, whatever folder is open
        self._workspace_fixed = workspace is not None
        self.opened: store.Opened | None = None
        self.workspace_problems: tuple = ()
        self._python_given = python_given  # the command line set the Python setup: it wins for this run

    def load_workspace(self) -> store.Opened | None:
        """Read the settings again: the workspace of the open folder (or --workspace) and the global ones."""
        folder = self.folder  # type: ignore[attr-defined]
        if not self._workspace_fixed:
            self.workspace_root = store.find_workspace(folder) if folder is not None else None
        outcome = store.open_run(self.workspace_root)
        self.workspace_problems = outcome.problems
        self.opened = outcome.value if outcome.ok else None
        if not outcome.ok:
            self.notify(_("The settings have problems (Instances > Workspace):") + "\n"  # type: ignore[attr-defined]
                        + "\n".join(p.message for p in outcome.problems[:3]), severity="warning", timeout=8)
        elif not self._python_given:
            setup = setup_from(self.opened)
            if setup is not None:
                self.python_setup = setup  # type: ignore[attr-defined]
        return self.opened

    def python_setup_saved(self, setup: PythonSetup) -> None:
        """Options > Python and Odoo was changed: with a workspace open, its settings keep it."""
        if self.opened is None or self.opened.root is None:
            return
        try:
            store.save_python(self.opened.root, {"interpreter": setup.interpreter, "odoo": setup.community,
                                                 "enterprise": setup.enterprise, "addons": setup.addons})
        except store.SettingsError as exc:
            self.notify(str(exc), severity="error")  # type: ignore[attr-defined]
            return
        self._python_given = False
        self.load_workspace()
        self.notify(_("Saved in the workspace's settings"), timeout=2)  # type: ignore[attr-defined]

    def workspace_lines(self) -> list[str]:
        if self.opened is None:
            lines = [_("The settings could not be read:"), ""]
            lines += [f"- {p.message}" for p in self.workspace_problems]
            return lines
        return store.summary_lines(store.describe(self.opened))

    async def workspace_command(self, command: int, info: object = None) -> None:
        if command == CM_WORKSPACE:
            await self.show_workspace()

    async def show_workspace(self) -> None:
        self.load_workspace()
        opened = self.opened
        folder = self.folder  # type: ignore[attr-defined]
        dialog = WorkspaceDialog(self.workspace_lines(),
                                 can_create=opened is not None and opened.root is None and folder is not None,
                                 can_trust=opened is not None and opened.root is not None
                                 and not opened.workspace.trusted)
        answer = await self.run_dialog(dialog)  # type: ignore[attr-defined]
        if answer == CM_WS_CREATE and folder is not None:
            try:
                created = store.init_workspace(folder)
            except store.SettingsError as exc:
                await self.run_dialog(information(_("Workspace"), str(exc)))  # type: ignore[attr-defined]
                return
            self.load_workspace()
            self.notify(_("Workspace {name} created in {path}").format(  # type: ignore[attr-defined]
                name=created.name, path=store.workspace_file(folder)), timeout=4)
        elif answer == CM_WS_TRUST and opened is not None and opened.root is not None:
            await self.trust_workspace(opened.root)

    async def trust_workspace(self, root: Path) -> bool:
        """Trust after an explicit Yes: the workspace's settings name the programs its routes run."""
        question = confirm(_("Trust this workspace?"), _(
            "{path}\n\nIts settings may name programs that Turbodoo then runs for its shell, docker and ssh "
            "routes. Trust only a workspace you made or checked.").format(path=root))
        if await self.run_dialog(question) != Command.YES:  # type: ignore[attr-defined]
            return False
        try:
            store.trust(root)
        except store.SettingsError as exc:
            await self.run_dialog(information(_("Workspace"), str(exc)))  # type: ignore[attr-defined]
            return False
        self.load_workspace()
        self.notify(_("Workspace trusted"), timeout=2)  # type: ignore[attr-defined]
        return True
