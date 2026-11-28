# SPDX-License-Identifier: GPL-3.0-or-later
"""The Turbodoo desktop: menu bar, desktop, status line, the Welcome window and the About dialog.

Keys (also shown in the menus and the status line):

=============  =====================================================
F10            the menu bar (Left/Right walk it, Enter or Down open)
Alt+letter     the menu of that letter (Alt+F File, Alt+W Window...)
F1             Help > About
Alt+F3         close the active window
Alt+X          exit
Esc            cancel a dialog or close a menu
Enter          the default button of a dialog
Tab            the next control of a dialog
=============  =====================================================

Every command goes through ``run_command``: menus, the status line and key
bindings post a ``CommandMessage`` and ``COMMANDS`` names what they may ask
for. While a dialog is open it owns the keyboard: the application's bindings
do nothing, so Alt+X never quits from under a dialog.
"""

from __future__ import annotations

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import Static
from textual_vision.app import Application
from textual_vision.constants import Command, WindowFlag
from textual_vision.events import CommandMessage
from textual_vision.frame import Frame
from textual_vision.menus import Menu, MenuItem, SubMenu
from textual_vision.status_line import StatusDef, StatusItem
from textual_vision.window import Window

from turbodoo.core.about import about_lines
from turbodoo.i18n import _
from turbodoo.services.about import about
from turbodoo.tui.compat import fix_alt_keys
from turbodoo.tui.dialogs import DialogScreen, about_box

CM_ABOUT = Command.USER + 1
CM_WELCOME = Command.USER + 2

# The names key bindings use, and the commands they post.
COMMANDS: dict[str, int] = {
    "QUIT": Command.QUIT,
    "CLOSE": Command.CLOSE,
    "ABOUT": CM_ABOUT,
    "WELCOME": CM_WELCOME,
}

THEME = "turbo-pascal"  # one of textual-vision's own themes


class WelcomeWindow(Window):
    """What Turbodoo shows when it starts: who it is, and the keys to go on."""

    DEFAULT_CSS = """
    WelcomeWindow { width: 60; height: 11; offset: 2 1; }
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
            yield Static(_("F10 menu   F1 about   Alt+F3 close   Alt+X exit"), id="welcome-keys", markup=False)


class TurbodooApp(Application):
    TITLE = "Turbodoo"
    ENABLE_COMMAND_PALETTE = False  # Textual's own palette (Ctrl+P) is not Turbo Vision's

    BINDINGS = [
        # priority: they must work whatever widget has the focus
        Binding("alt+x", "command('QUIT')", "Exit", show=False, priority=True),
        Binding("alt+f3", "command('CLOSE')", "Close", show=False, priority=True),
        Binding("f1", "command('ABOUT')", "About", show=False, priority=True),
    ]

    def __init__(self) -> None:
        fix_alt_keys()  # the TUI's own terminal compatibility (turbodoo.tui.compat)
        super().__init__(theme=THEME)

    # ------------------------------------------------------------ the shell
    def init_menu_bar(self) -> Menu:
        return Menu(items=[
            SubMenu(_("~F~ile"),
                    MenuItem(_("E~x~it"), Command.QUIT, "Alt+X")),
            SubMenu(_("~W~indow"),
                    MenuItem(_("~W~elcome"), CM_WELCOME),
                    MenuItem(_("~C~lose"), Command.CLOSE, "Alt+F3")),
            SubMenu(_("~H~elp"),
                    MenuItem(_("~A~bout..."), CM_ABOUT, "F1")),
        ])

    def init_status_line(self) -> list[StatusDef]:
        return [StatusDef(0, 0xFFFF, [
            StatusItem(_("~F1~ About"), "f1", CM_ABOUT),
            StatusItem(_("~F10~ Menu"), "f10", Command.MENU),
            StatusItem(_("~Alt+X~ Exit"), "alt+x", Command.QUIT),
        ])]

    def on_mount(self) -> None:
        self.show_welcome()

    # ------------------------------------------------------------ windows
    def windows(self) -> list[Window]:
        return list(self.desktop.query(Window)) if self.desktop is not None else []

    def active_window(self) -> Window | None:
        current = self.desktop.current if self.desktop is not None else None
        return current if isinstance(current, Window) else None

    def show_welcome(self) -> WelcomeWindow:
        for window in self.windows():
            if isinstance(window, WelcomeWindow):
                self.desktop.current = window
                return window
        window = WelcomeWindow(about_lines(about()))
        self.insert_window(window)
        return window

    def close_window(self, window: Window) -> None:
        window.close()

    async def run_dialog(self, dialog) -> Command:
        """Run ``dialog`` modally and return the command it ended with. Call from a worker."""
        return await self.push_screen_wait(DialogScreen(dialog))

    # ------------------------------------------------------------ commands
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
        if command == Command.QUIT:
            self.exit(0)
        elif command == Command.MENU:
            if self.menu_bar is not None and not self.menu_bar.active:
                self.menu_bar.activate()
        elif command == Command.CLOSE:
            window = self.active_window()
            if window is not None:
                self.close_window(window)
        elif command == CM_WELCOME:
            self.show_welcome()
        elif command == CM_ABOUT:
            await self.run_dialog(about_box(about_lines(about())))


def run() -> int:
    """Run the TUI until the user exits; the exit code for the CLI."""
    result = TurbodooApp().run()
    return result if isinstance(result, int) else 0
