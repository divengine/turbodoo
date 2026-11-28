# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/dialogs.py (DialogScreen, _Dialog, MessageBox),
# 6e85a4ea1a4550a65630b1360732d496308c192d;
# changes: textual-vision's own Frame instead of Divide's RuleFrame; no shadows, input histories
# or Divide colour roles; MessageBox sized from cell widths; Turbodoo's about box.
"""Turbo Vision dialogs over the desktop.

- ``DialogScreen`` runs one dialog modally: the desktop stays visible behind it
  and Esc cancels it. ``await app.run_dialog(dialog)`` returns the command the
  dialog ended with (``Command.OK``, ``Command.CANCEL``...). Call it from a
  worker.
- ``Dialog`` composes its controls inside the window's content and keeps Turbo
  Vision's rule that Enter in an input line or a cluster presses the default
  button.
- ``MessageBox`` is text and a row of buttons; a button's hotkey letter, with
  or without Alt, presses it.
"""

from __future__ import annotations

from collections.abc import Sequence

from rich.cells import cell_len
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.screen import ModalScreen
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.cluster import Cluster
from textual_vision.constants import Command
from textual_vision.dialogs import Dialog as TVDialog
from textual_vision.frame import Frame
from textual_vision.input_line import InputLine

from turbodoo.i18n import _

# Textual runs the handler of every class in the MRO unless prevent_default() is
# called, so handlers here never call super(): they prevent_default() when they
# replace the base behaviour and simply return when they extend it.


class DialogScreen(ModalScreen[Command]):
    """Runs one dialog modally over the desktop (no dimming, centred)."""

    DEFAULT_CSS = """
    DialogScreen { align: center middle; background: transparent; layers: windows; }
    """
    BINDINGS = [Binding("escape", "cancel", show=False)]

    def __init__(self, dialog: TVDialog) -> None:
        super().__init__()
        self.dialog = dialog
        self._dismissed = False

    def compose(self) -> ComposeResult:
        yield self.dialog

    def action_cancel(self) -> None:
        self.dialog.end_modal(Command.CANCEL)

    def on_dialog_dialog_closed(self, message: TVDialog.DialogClosed) -> None:
        message.stop()
        if not self._dismissed:  # the dialog may post more than once while it closes
            self._dismissed = True
            self.dismiss(message.result)


class Dialog(TVDialog):
    """A dialog whose children are composed inside the window content."""

    DEFAULT_CSS = """
    Dialog > .tv-window-content { margin: 1 2; layout: vertical; }
    Dialog .dlg-text { color: $text; background: $surface; width: 1fr; height: auto; }
    Dialog .dlg-buttons { height: 2; align-horizontal: center; margin-top: 1; }
    Dialog .dlg-buttons Button { margin: 0 1; }
    """

    def compose_content(self) -> ComposeResult:
        yield from ()

    def compose(self) -> ComposeResult:
        yield Frame(title=self.title, flags=self.window_flags, active=True)
        with Container(classes="tv-window-content"):
            yield from self.compose_content()

    def on_key(self, event: events.Key) -> None:
        # Enter in an input line or a cluster presses the default button, as in Turbo Vision.
        if event.key == "enter" and isinstance(self.current, (InputLine, Cluster)):
            default = next((b for b in self.query(Button) if b.is_default), None)
            if default is not None:
                event.stop()
                event.prevent_default()
                default.press()


class MessageBox(Dialog):
    """Text plus a row of buttons; the first button is the default one."""

    def __init__(self, title: str, text: str, buttons: Sequence[tuple[str, Command, str]], *, width: int = 52) -> None:
        super().__init__(title=title)
        self._text = text
        self._buttons = list(buttons)
        inner = width - 6  # frame and margins
        lines = sum(max(1, -(-cell_len(part) // inner)) for part in text.split("\n"))
        self.styles.width = width
        self.styles.height = lines + 7

    def compose_content(self) -> ComposeResult:
        yield Static(self._text, classes="dlg-text", markup=False)
        with Horizontal(classes="dlg-buttons"):
            for index, (label, command, button_id) in enumerate(self._buttons):
                yield Button(label, command, is_default=(index == 0), id=button_id)

    def on_command_message(self, message) -> None:
        # a button of the box's own (beyond OK, Cancel, Yes, No) ends it with its command too
        own = {command for _label, command, _id in self._buttons}
        if message.command in own and message.command not in (Command.OK, Command.CANCEL, Command.YES, Command.NO):
            message.stop()
            message.prevent_default()
            self.end_modal(message.command)

    def on_key(self, event: events.Key) -> None:
        if event.character and len(event.character) == 1:
            letter = event.character.lower()
            for button in self.query(Button):
                if button.hotkey == letter:
                    event.stop()
                    event.prevent_default()
                    button.press()
                    return


def about_box(lines: Sequence[str]) -> MessageBox:
    """Help > About: the lines of the *about* service, and OK."""
    return MessageBox(_("About"), "\n".join(lines), [(_("O~K~"), Command.OK, "ok")], width=56)
