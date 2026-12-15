# SPDX-License-Identifier: GPL-3.0-or-later
"""File operations of the Explorer: TurboFrame's ``ExplorerMixin`` (``turboframe.ui.explorer``), with what is
Turbodoo's own.

New file and folder, rename, delete, move and copy (cut and paste, Move to..., drag and drop) are TurboFrame's:
nothing is created, moved or deleted outside the open folder, the open folder itself is never deleted, open
editors follow a renamed or moved file, and a file with unsaved changes is never replaced or closed by an
operation. Turbodoo adds:

- on an Odoo module, the local menu's Add model and, on a Python file of one, Add fields (``turbodoo.tui.rad``),
  Add controller and Add OWL component (``turbodoo.tui.rad_web``);
- Enter on a symbol opens its file at the symbol's line (``go_to_symbol``);
- the Outline follows a renamed or moved file, and the status line the bar.
"""

from __future__ import annotations

from pathlib import Path

from textual_vision.menus import MenuItem, Separator
from turboframe.ui import explorer as _tf

from turbodoo.i18n import _
from turbodoo.services.rad import module_of
from turbodoo.tui.explorer import ExplorerTree, ExplorerWindow
from turbodoo.tui.rad import CM_ADD_FIELDS, CM_ADD_MODEL
from turbodoo.tui.rad_web import CM_ADD_COMPONENT, CM_ADD_CONTROLLER

CLASSES = ("class", "model", "transient", "abstract")  # the symbols Add fields adds to


class ExplorerMixin(_tf.ExplorerMixin):
    """The Explorer's file operations (mixed into the app)."""

    EXPLORER = ExplorerWindow
    NEW_FILE_EXAMPLE = "models/library_book.py"

    def extra_local_items(self, tree: ExplorerTree) -> list[MenuItem | Separator]:
        selected = tree.selected_path
        module = module_of(selected, self.folder) if selected is not None else None
        python = module is not None and selected.suffix == ".py"
        return [MenuItem(_('Add mod~e~l to module...'), CM_ADD_MODEL, "", disabled=module is None),
                MenuItem(_('Add f~i~elds...'), CM_ADD_FIELDS, "", disabled=not python),
                MenuItem(_('Add con~t~roller...'), CM_ADD_CONTROLLER, "", disabled=module is None),
                MenuItem(_('Add O~W~L component...'), CM_ADD_COMPONENT, "", disabled=module is None)]

    async def extra_local_action(self, tree: ExplorerTree, command: int) -> None:
        if command == CM_ADD_MODEL:
            await self.add_model(tree.selected_path)  # type: ignore[attr-defined]
        elif command == CM_ADD_FIELDS:
            member = tree.member
            await self.add_fields(tree.selected_path,  # type: ignore[attr-defined]
                                  member.name if member is not None and member.kind in CLASSES else None)
        elif command == CM_ADD_CONTROLLER:
            await self.add_controller(tree.selected_path)  # type: ignore[attr-defined]
        elif command == CM_ADD_COMPONENT:
            await self.add_component(tree.selected_path)  # type: ignore[attr-defined]

    def go_to_member(self, window, member) -> None:
        self.go_to_symbol(window, member)  # type: ignore[attr-defined]

    def paths_moved(self, old: Path, new: Path) -> None:
        super().paths_moved(old, new)
        outline = self.outline()  # type: ignore[attr-defined]
        if outline is not None and outline.source is not None:
            outline.load(outline.source)

    def explorer_cursor_moved(self, tree: ExplorerTree) -> None:
        self.update_status()  # type: ignore[attr-defined]


__all__ = ["ExplorerMixin"]
