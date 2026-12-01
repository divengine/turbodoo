# SPDX-License-Identifier: GPL-3.0-or-later
"""Turbo Vision dialogs: TurboFrame's (``turboframe.ui.dialogs``), with Turbodoo's own questions.

The dialog screen, message boxes, the file dialog, Find and Replace, Go to line and the input dialog are
TurboFrame's; this module re-exports them, so the interface keeps importing them from here, and sets what is
Turbodoo's choice: typing in a file dialog's name line replaces the name or the wildcard. Turbodoo's own
boxes follow: About, the question about unsaved changes, and the one about a file changed on disk.
"""

from __future__ import annotations

from textual_vision.constants import Command
from turboframe.ui.dialogs import (
    CM_BROWSE,
    CM_CHANGE_ALL,
    DialogScreen,
    FileDialog,
    FileList,
    GotoLineDialog,
    InputDialog,
    MessageBox,
    SearchDialog,
    TVDialog,
    _Dialog,
    browse_into,
    confirm,
    file_info,
    information,
    replace_prompt,
    shown_path,
)

from turbodoo.i18n import _
from turbodoo.tui import history  # noqa: F401 (the input lines' histories go to Turbodoo's preferences)

__all__ = ["CM_BROWSE", "CM_CHANGE_ALL", "Dialog", "DialogScreen", "FileDialog", "FileList", "GotoLineDialog",
           "InputDialog", "MessageBox", "SearchDialog", "TVDialog", "_Dialog", "about_box", "browse_into", "confirm",
           "file_info", "information", "overwrite_changed", "replace_prompt", "save_changes", "shown_path"]

FileDialog.SELECT_NAME = True  # typing replaces the name or the wildcard, in every file dialog (browse_into too)
Dialog = TVDialog  # the name the rest of Turbodoo uses


def about_box(lines) -> MessageBox:
    """Help > About: the lines of the *about* service, and OK."""
    return MessageBox(_("About"), "\n".join(lines), [(_("O~K~"), Command.OK, "ok")], width=56)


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
