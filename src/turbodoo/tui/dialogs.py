# SPDX-License-Identifier: GPL-3.0-or-later
"""Turbo Vision dialogs: TurboFrame's (``turboframe.ui.dialogs``), with Turbodoo's own questions.

The dialog screen, message boxes, the file dialog, Find and Replace, Go to line and the input dialog are
TurboFrame's; this module re-exports them, so the interface keeps importing them from here, and sets what is
Turbodoo's choice: typing in a file dialog's name line replaces the name or the wildcard. The question about
unsaved changes and the one about a file changed on disk are TurboFrame's editor flows'
(``turboframe.ui.editing``); About is Turbodoo's own.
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

from turboframe.ui.editing import overwrite_changed, save_changes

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
