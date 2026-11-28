# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/ui/dialogs.py (DialogScreen, _Dialog, MessageBox),
# 6e85a4ea1a4550a65630b1360732d496308c192d;
# changes: textual-vision's own Frame instead of Divide's RuleFrame; no shadows, input histories
# or Divide colour roles; MessageBox sized from cell widths; Turbodoo's about box.
# Adapted from divengine/divide, src/divide/ui/dialogs.py (FileList, FileDialog, SearchDialog,
# GotoLineDialog, shown_path), ecad7e0b70df57a09eba89454430cb8191ffa5a5;
# changes: no input histories, list filter or passive scroll bar; textual-vision's ListBox colours;
# Find without Replace, origin or prompt; the folder chooser lists hidden folders too.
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

import fnmatch
from collections.abc import Sequence
from pathlib import Path

from rich.cells import cell_len
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.cluster import CheckBoxes, Cluster, RadioButtons
from textual_vision.constants import Command
from textual_vision.dialogs import Dialog as TVDialog
from textual_vision.frame import Frame
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from textual_vision.list_box import ListBox

from turbodoo.core.search import SearchOptions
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


def information(title: str, text: str) -> MessageBox:
    return MessageBox(title, text, [(_("O~K~"), Command.OK, "ok")], width=max(40, min(72, len(text) + 8)))


def save_changes(name: str) -> MessageBox:
    """Closing a window (or Turbodoo) with unsaved changes: Yes saves, No discards, Cancel keeps it open."""
    return MessageBox(_("Unsaved changes"), _("{name} has been modified. Save it?").format(name=name),
                      [(_("~Y~es"), Command.YES, "yes"), (_("~N~o"), Command.NO, "no"),
                       (_("Cancel"), Command.CANCEL, "cancel")], width=56)


def overwrite_changed(name: str) -> MessageBox:
    """The file changed on disk since it was opened: replace it, or keep the disk's version."""
    return MessageBox(_("File changed on disk"),
                      _("{name} was changed by another program since it was opened.\n"
                        "Overwrite it with the editor's text?").format(name=name),
                      [(_("~O~verwrite"), Command.YES, "yes"), (_("Cancel"), Command.CANCEL, "cancel")], width=60)


def shown_path(path: Path) -> str:
    """``path`` with the home folder as ``~``, as a shell shows it."""
    try:
        return "~/" + path.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(path)


class FileList(ListBox):
    """The entries of the folder; reports the one under the bar and accepts on a double click or Enter."""

    can_focus = True  # Tab brings the keys here, not only Turbo Vision's focus

    def __init__(self, dialog: "FileDialog", **kwargs) -> None:
        super().__init__(**kwargs)
        self._dialog = dialog

    def focus_item(self, item: int) -> None:
        super().focus_item(item)
        self._dialog.entry_focused(self.focused)

    def select_item(self, item: int) -> None:
        self._dialog.entry_chosen(item)

    def on_click(self, event: events.Click) -> None:
        if event.chain >= 2:
            self.select_item(self.focused)


class FileDialog(Dialog):
    """Open / Save As / Open Folder, laid out as Turbo Pascal's: the name line, the entries, the buttons
    at the right, the folder below. With ``folders`` only folders are listed and ``.`` (or OK on an
    empty name) chooses the folder shown. ``chosen`` holds the path once the dialog ends with OK."""

    DEFAULT_CSS = """
    FileDialog { width: 70; height: 22; }
    FileDialog > .tv-window-content { margin: 1 1; }
    FileDialog .fd-body { height: 1fr; padding: 0 1; }
    FileDialog .fd-left { width: 1fr; height: 1fr; }
    FileDialog .fd-files-label { margin-top: 1; }
    FileDialog FileList { width: 1fr; height: 1fr; margin-bottom: 1; }
    FileDialog .fd-buttons { width: 13; height: 1fr; margin-left: 2; padding-top: 1; }
    FileDialog .fd-buttons Button { width: 12; margin-bottom: 1; }
    FileDialog .fd-info { width: 1fr; height: 1; padding: 0 1; }
    """

    def __init__(self, title: str, directory: Path, *, name: str = "", pattern: str = "*",
                 ok_label: str = "", folders: bool = False) -> None:
        super().__init__(title=title)
        self.folders = folders
        self.directory = directory.expanduser().resolve()
        self.pattern = "." if folders else pattern
        self.ok_label = ok_label or (_("O~K~") if folders else _("~O~pen"))
        self.chosen: Path | None = None
        self.input = InputLine(max_len=1024)
        self.input.data = name or self.pattern
        self.list = FileList(self)
        self.info = Static("", classes="fd-info dlg-text", markup=False)
        self._entries: list[str] = []
        self._syncing = False

    def compose_content(self) -> ComposeResult:
        with Horizontal(classes="fd-body"):
            with Vertical(classes="fd-left"):
                yield Label(_("~N~ame (. is the folder shown)") if self.folders else _("~N~ame"), link=self.input)
                yield self.input
                yield Label(_("~F~olders") if self.folders else _("~F~iles"), link=self.list,
                            classes="fd-files-label")
                yield self.list
            with Vertical(classes="fd-buttons"):
                yield Button(self.ok_label, Command.OK, is_default=True, id="ok")
                yield Button(_("Cancel"), Command.CANCEL, id="cancel")
        yield self.info

    def on_mount(self) -> None:
        self.call_after_refresh(self._load)
        self.call_after_refresh(self.input.select_all)  # typing replaces the name or the wildcard

    def _load(self) -> None:
        try:
            children = sorted(self.directory.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as exc:
            self.app.notify(_("{folder} cannot be read: {why}").format(folder=shown_path(self.directory),
                                                                        why=exc.strerror or exc), severity="error")
            children = []
        entries = [] if self.directory.parent == self.directory else [".."]
        for child in children:
            try:
                folder = child.is_dir()
            except OSError:
                continue
            if folder:
                if child.name not in (".git", "__pycache__"):
                    entries.append(child.name + "/")
            elif not self.folders and not child.name.startswith(".") and fnmatch.fnmatch(child.name, self.pattern):
                entries.append(child.name)
        self._entries = entries
        self._syncing = True
        self.list.set_list(entries)
        self._syncing = False
        self.info.update(shown_path(self.directory))

    def entry_focused(self, index: int) -> None:
        if self._syncing or not (0 <= index < len(self._entries)):
            return
        entry = self._entries[index]
        if not entry.endswith("/") and entry != "..":
            self.input.data = entry
            self.input._cursor_pos = len(entry)
            self.input.refresh()

    def entry_chosen(self, index: int) -> None:
        if 0 <= index < len(self._entries):
            self.accept(self._entries[index])

    def accept(self, text: str) -> None:
        text = text.strip()
        if self.folders and text in ("", "."):
            self.chosen = self.directory
            self.end_modal(Command.OK)
            return
        if not text:
            return
        target = Path(text).expanduser()
        if not target.is_absolute():
            target = self.directory / target
        if not self.folders and any(ch in target.name for ch in "*?["):
            if target.parent.is_dir():
                self.directory, self.pattern = target.parent.resolve(), target.name
                self._load()
            return
        if target.is_dir():
            self.directory = target.resolve()
            self.input.data = self.pattern
            self.input._cursor_pos = len(self.input.data)
            self.input.refresh()
            self._load()
            return
        if self.folders:
            self.app.notify(_("No such folder: {path}").format(path=shown_path(target)), severity="error")
            return
        if not target.parent.is_dir():
            self.app.notify(_("No such folder: {path}").format(path=shown_path(target.parent)), severity="error")
            return
        self.chosen = target.resolve()
        self.end_modal(Command.OK)

    def on_command_message(self, message) -> None:
        if message.command == Command.OK:
            message.stop()
            message.prevent_default()  # Dialog would end_modal(OK) without a chosen path
            if self.current is self.list and 0 <= self.list.focused < len(self._entries):
                entry = self._entries[self.list.focused]
                if entry.endswith("/") or entry == "..":
                    self.accept(entry)
                    return
            self.accept(self.input.data)

    def on_key(self, event: events.Key) -> None:
        if event.key == "enter" and self.input.has_focus:
            event.stop()
            event.prevent_default()
            self.accept(self.input.data)


class SearchDialog(Dialog):
    """Search > Find, laid out like Turbo Pascal's. After OK, ``search_text`` and ``options`` hold the input."""

    DEFAULT_CSS = """
    SearchDialog { width: 62; height: 15; }
    SearchDialog InputLine { margin-bottom: 1; }
    SearchDialog .sd-row { height: auto; }
    SearchDialog .sd-col { width: 1fr; height: auto; }
    SearchDialog Cluster { margin-bottom: 1; width: 1fr; }
    """

    def __init__(self, *, query: str, options: SearchOptions) -> None:
        super().__init__(title=_("Find"))
        self.query_input = InputLine(max_len=1024)
        self.query_input.data = query
        self.flags = CheckBoxes([_("~C~ase sensitive"), _("~W~hole words only"), _("~R~egular expression")])
        self.flags.value = int(options.case_sensitive) | int(options.whole_words) << 1 | int(options.regex) << 2
        self.direction = RadioButtons([_("Forwar~d~"), _("~B~ackward")])
        self.direction.value = 2 if options.backward else 1
        self.search_text = query
        self.options = options

    def compose_content(self) -> ComposeResult:
        yield Label(_("~T~ext to find"), link=self.query_input)
        yield self.query_input
        with Horizontal(classes="sd-row"):
            with Vertical(classes="sd-col"):
                yield Label(_("Options"), link=self.flags)
                yield self.flags
            with Vertical(classes="sd-col"):
                yield Label(_("Direction"), link=self.direction)
                yield self.direction
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.query_input.select_all)  # typing replaces the last search

    def on_command_message(self, message) -> None:
        if message.command == Command.OK:  # Dialog's own handler then ends the modal
            bits = self.flags.value
            self.search_text = self.query_input.data
            self.options = SearchOptions(case_sensitive=bool(bits & 1), whole_words=bool(bits & 2),
                                         regex=bool(bits & 4), backward=self.direction.value == 2)


class GotoLineDialog(Dialog):
    DEFAULT_CSS = """
    GotoLineDialog { width: 40; height: 10; }
    GotoLineDialog InputLine { width: 15; }
    """

    def __init__(self, line: int) -> None:
        super().__init__(title=_("Go to Line Number"))
        self.input = InputLine(max_len=9)
        self.input.data = str(line)
        self.line: int | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("Enter new line ~n~umber"), link=self.input)
        yield self.input
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("O~K~"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.input.select_all)  # typing replaces the current line number

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        try:
            self.line = int(self.input.data.strip())
        except ValueError:
            self.app.notify(_("Not a line number"), severity="error")
            return False
        return self.line >= 1
