# SPDX-License-Identifier: GPL-3.0-or-later
"""Search > Find in files (Shift+F2, Borland Pascal's Tools > Grep): a text in every file of the open folder.

TurboFrame's (``turboframe.ui.findfiles``), the code this module held: git's list of the folder's files (or a
walk without caches, virtual environments and ``node_modules``), the masks, the Find dialog's options, the
files open in editors searched as they are being edited, and the bounds for all of Odoo's addons (files,
matches, seconds). Turbodoo gives what is its own:

- the masks' example, Odoo's kinds of files (``*.py;*.xml``);
- the open folder, the editors and the text to start with (the active editor's selection, or the editor the
  Outline shows);
- what is said without a folder (how to open one), and the results along the bottom of the editors' place.
"""

from __future__ import annotations

from pathlib import Path

from turboframe.ui import findfiles as _tf
from turboframe.ui.findfiles import *  # noqa: F401,F403
from turboframe.ui.findfiles import FindResultsWindow

from turbodoo.i18n import _
from turbodoo.tui.dialogs import information

_tf.FindInFilesDialog.MASK_HINT = "*.py;*.xml"  # Odoo's kinds of files


class FindInFilesMixin(_tf.FindInFilesMixin):
    """Search > Find in files (mixed into the app): TurboFrame's, with Turbodoo's hooks."""

    def find_files_edited(self) -> list[tuple[Path | None, str]]:
        return [(window.path, window.editor.text) for window in self.editors()]  # type: ignore[attr-defined]

    def find_files_selection(self) -> str:
        editor = self.active_editor()  # type: ignore[attr-defined]
        selected = editor.editor.selected_text if editor is not None else ""
        return selected if "\n" not in selected else ""

    async def find_files_no_root(self) -> None:
        await self.run_dialog(information(  # type: ignore[attr-defined]
            _('Find in files'), _('Open a folder first: File > Open Folder (Ctrl+O).')))

    def show_find_results(self, window: FindResultsWindow) -> FindResultsWindow:
        return self.open_results_window(window)  # type: ignore[attr-defined]
