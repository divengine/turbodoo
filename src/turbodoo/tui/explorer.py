# SPDX-License-Identifier: GPL-3.0-or-later
"""Explorer: the folder the user opened, as a tree; a Python file unfolds into its symbols.

The tree is TurboFrame's ``ExplorerTree`` (``turboframe.ui.explorer``): Enter opens a file, Right or Space
unfolds a folder or a file, typing filters, Ins, F7, F2, Del, Ctrl+X/C/V and Ctrl+R are the file operations,
Alt+F10 or a right click the local menu, drag and drop moves; git's state is drawn beside each name. What is
Turbodoo's own:

- a Python file unfolds into the symbols of ``turbodoo.core.pysymbols`` (Odoo models, fields, methods), from its
  open editor when it has one (unsaved changes included), else from disk;
- an Odoo addon's folder (one with ``__manifest__.py``) is marked ``♦`` with its version; with the bar on it, the
  status line sums up its manifest (``turbodoo.services.addons``: read as data, never run);
- the folders are not watched (Ctrl+R refreshes): TurboFrame's watching needs its ``watch`` extra, which
  Turbodoo does not install.
"""

from __future__ import annotations

from pathlib import Path

from rich.style import Style
from rich.text import Text
from turboframe.ui import explorer as _tf
from turboframe.ui.explorer import FileEntry, MemberEntry  # noqa: F401 (the rest of Turbodoo, its tests)

from turbodoo.core.addons import MANIFEST, Addon, parse_manifest
from turbodoo.core.pysymbols import ICONS, Symbol
from turbodoo.core.pysymbols import outline as python_outline
from turbodoo.core.websymbols import ICONS as WEB_ICONS
from turbodoo.services.addons import read_addon, read_manifest
from turbodoo.tui import themes

KIND_SLOTS = {"model": "lightcyan", "transient": "lightcyan", "abstract": "lightcyan", "class": "lightcyan",
              "method": "yellow", "function": "yellow", "field": "lightgreen", "attribute": "lightmagenta",
              # XML, JavaScript and stylesheets (turbodoo.core.websymbols)
              "record": "lightcyan", "view": "lightcyan", "action": "yellow", "menu": "lightgreen",
              "template": "lightcyan", "component": "lightcyan", "registry": "lightmagenta", "patch": "lightcyan",
              "selector": "lightcyan", "variable": "lightgreen", "mixin": "yellow", "at-rule": "lightmagenta"}
ICONS = {**ICONS, **WEB_ICONS}


def symbol_text(symbol: Symbol) -> Text:
    """``M SaleOrder [sale.order]``: the kind's letter in its colour, then the label."""
    letter = ICONS.get(symbol.kind, "-")
    colour = themes.current().hex(KIND_SLOTS.get(symbol.kind, "lightgray"))
    return Text.assemble((letter, Style(color=colour, bold=True)), " ", symbol.label)


class ExplorerTree(_tf.ExplorerTree):
    """TurboFrame's tree: Python files unfold into their symbols, Odoo addons are marked."""

    watcher_factory = None  # no folder watching: Ctrl+R refreshes

    def __init__(self, path: str | Path, *, icons: str = _tf.icons_mod.PLAIN, **kwargs) -> None:
        super().__init__(path, icons=icons, **kwargs)
        # Odoo addons: a folder's mark (None: not an addon; "": an addon without a version), its summary
        self._addon_marks: dict[Path, str | None] = {}
        self._addons: dict[Path, Addon | None] = {}

    # ------------------------------------------------------------ Python files
    def unfolds(self, path: Path) -> bool:
        return path.suffix == ".py"

    def members(self, path: Path, text: str) -> list[Symbol]:
        return python_outline(text).symbols

    def member_label(self, member: Symbol) -> Text:
        return symbol_text(member)

    # ------------------------------------------------------------ Odoo addons
    def folder_mark(self, path: Path) -> Text | None:
        mark = self.addon_mark(path)
        if mark is None:
            return None
        text = Text("♦", Style(color=themes.current().hex(KIND_SLOTS["model"]), bold=True))
        if mark:
            text.append(f" {mark}", Style(dim=True))
        return text

    def forget_folder_marks(self) -> None:
        self.forget_addons()

    def addon_mark(self, folder: Path) -> str | None:
        """The version of the addon at ``folder`` ("" without one, "?" with an unreadable manifest), or None
        when it is not an addon. Only the manifest is read, once (Ctrl+R reads again)."""
        if folder not in self._addon_marks:
            mark = None
            manifest = folder / MANIFEST
            try:
                found = manifest.is_file()
            except OSError:
                found = False
            if found:
                text, _why = read_manifest(manifest)
                parsed = parse_manifest(text)[0] if text is not None else None
                mark = (parsed.version or "") if parsed is not None else "?"
            self._addon_marks[folder] = mark
        return self._addon_marks[folder]

    def addon_at(self, folder: Path) -> Addon | None:
        """The addon at ``folder`` (its manifest and files), or None."""
        if folder not in self._addons:
            self._addons[folder] = read_addon(folder) if self.addon_mark(folder) is not None else None
        return self._addons[folder]

    def forget_addons(self) -> None:
        self._addon_marks.clear()
        self._addons.clear()

    def hint(self) -> str:
        """The status line's text: the addon under the bar summed up, else the keys."""
        node = self.cursor_node
        data = node.data if node is not None else None
        if type(data) is _tf.DirEntry and node.allow_expand:
            addon = self.addon_at(data.path)
            if addon is not None:
                return addon.summary()
        return super().hint()


class ExplorerWindow(_tf.ExplorerWindow):
    """Window > Explorer: the open folder (Ctrl+B)."""

    TREE = ExplorerTree
