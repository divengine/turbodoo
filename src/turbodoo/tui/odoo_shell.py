# SPDX-License-Identifier: GPL-3.0-or-later
"""Run > Odoo shell: ``odoo-bin shell`` on a database the user names, in a console window
(docs/architecture/console.md, sections 4 to 7).

The console is TurboFrame's (``turboframe.ui.console``, its ``console`` extra): a real terminal, every key for the
program but Ctrl+], which gives the keyboard back to the desktop. Turbodoo never offers a system shell: its
consoles run Odoo's shell only, so TurboFrame's New console is not in any menu.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from textual_vision.constants import Command
from turboframe.ui.console import ConsoleMixin, ConsoleView, ConsoleWindow, local_session

from turbodoo.i18n import _
from turbodoo.services import debug as dbg
from turbodoo.tui.debug import CM_START, OdooDialog, confirm_start
from turbodoo.tui.dialogs import MessageBox, information

CM_ODOO_SHELL = Command.USER + 450
SHELL_COMMANDS = frozenset({CM_ODOO_SHELL})


def console_hint() -> str:
    """The status line while a console is the active window: how to leave it, always."""
    return _("Ctrl+] back to the desktop · Shift+PgUp history")


class OdooShellWindow(ConsoleWindow):
    """A console running an Odoo shell. Its close icon goes through the application, which asks first while the
    shell still runs."""

    def on_command_message(self, message) -> None:
        if message.command == Command.CLOSE and hasattr(self.app, "request_close"):
            message.stop()
            message.prevent_default()  # not the window's own close: the application decides
            self.app.request_close(self)

    @property
    def running(self) -> bool:
        """The shell started and has not ended."""
        return self.view.session is not None and not self.view.ended


def console_has_keyboard(widget: object) -> bool:
    """Whether ``widget`` (the focused one) is a console that has the keyboard: Turbodoo's shortcuts are then the
    program's keys, until Ctrl+] gives the keyboard back."""
    return isinstance(widget, ConsoleView) and not widget.released


def end_shells_box(windows: list[OdooShellWindow]) -> MessageBox:
    """Closing (or leaving) with shells still running: one question for all of them. Cancel is the default:
    Enter keeps them."""
    names = "\n".join(f"  {window.title}" for window in windows)
    text = (_("This Odoo shell is still running:") if len(windows) == 1 else
            _("These Odoo shells are still running:")) + "\n" + names + "\n\n" + _(
        "Closing ends it. What was not committed (env.cr.commit()) is undone.")
    return MessageBox(_("Odoo shell running"), text,
                      [(_("Cancel"), Command.CANCEL, "cancel"), (_("~E~nd"), Command.YES, "yes")], width=64)


class OdooShellMixin(ConsoleMixin):
    """Run > Odoo shell, mixed into the app (TurboFrame's ConsoleMixin, without its New console)."""

    CONSOLE_IN_WEB = True  # web mode offers it too: docs/architecture/console.md, 7

    def _shell_init(self) -> None:
        self._shell_fields = ("", "", "")  # what the Odoo shell dialog had (database, config, arguments)

    def console_offered(self) -> bool:
        """TurboFrame's rule (not where programs may not run), and the console's packages present: a build without
        them (pyavt; pywinpty on Windows) offers no shell it could not open."""
        needed = ("avt", "winpty") if sys.platform == "win32" else ("avt",)
        return super().console_offered() and all(importlib.util.find_spec(name) is not None for name in needed)

    def console_menu_items(self) -> list:
        return []  # no system shell: Turbodoo's consoles run Odoo's shell only

    def shell_windows(self) -> list[OdooShellWindow]:
        return [w for w in self.windows() if isinstance(w, OdooShellWindow)]  # type: ignore[attr-defined]

    def running_shells(self) -> list[OdooShellWindow]:
        return [w for w in self.shell_windows() if w.running]

    async def confirm_end_shells(self, windows: list[OdooShellWindow]) -> bool:
        """True when nothing runs in ``windows``, or the user agrees to end it."""
        running = [w for w in windows if w.running]
        if not running:
            return True
        return await self.run_dialog(end_shells_box(running)) == Command.YES  # type: ignore[attr-defined]

    async def open_odoo_shell(self) -> OdooShellWindow | None:
        """The dialog (database, configuration, arguments), the confirmation, then the window."""
        if not self.console_offered():
            await self.run_dialog(information(_("Odoo shell"), _(  # type: ignore[attr-defined]
                "This session may not run programs: the Odoo shell is not available here.")))
            return None
        database, config, args = self._shell_fields
        dialog = OdooDialog(self.effective_setup(), database, config, args,  # type: ignore[attr-defined]
                            self.folder or Path.cwd(), shell=True)  # type: ignore[attr-defined]
        if await self.run_dialog(dialog) != Command.OK or dialog.target is None:  # type: ignore[attr-defined]
            return None
        self._shell_fields = (dialog.database.data.strip(), dialog.config.data.strip(), dialog.args.data.strip())
        target = dialog.target
        if await self.run_dialog(confirm_start(target, dbg.database_server(target))) != CM_START:  # type: ignore[attr-defined]
            return None
        window = OdooShellWindow(target.title, local_session(target.argv, cwd=target.directory),
                                 number=self.free_number())  # type: ignore[attr-defined]
        self.insert_in_editor_area(window)  # type: ignore[attr-defined]
        self.call_after_refresh(window.view.focus)  # type: ignore[attr-defined]
        return window

    async def shell_command(self, command: int, info: object = None) -> None:
        if command == CM_ODOO_SHELL:
            await self.open_odoo_shell()
