# SPDX-License-Identifier: GPL-3.0-or-later
"""Go to definition (F12, Ctrl+click) for an addon's frontend files, where the language server does not apply.

In XML, on an ``inherit_id``, ``ref``, ``parent``, ``action``, ``groups``,
``t-call`` or ``t-inherit`` value; in JavaScript, on a component's
``static template``; in ``__manifest__.py``, on a ``data`` or ``assets``
entry. The declaration (or the file) opens at its place; several (a glob)
are listed in a Declarations window; what cannot be resolved in the open
folder or the configured Odoo roots is said in a message, never guessed.
Anywhere else in a Python file, F12 goes on to the language server.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from turboframe.ui.windows import LocationsWindow, MessageItem

from turbodoo.core import webrefs
from turbodoo.i18n import _, ngettext
from turbodoo.services import webrefs as refs
from turbodoo.tui.dialogs import shown_path

NAVIGABLE = (".xml", ".html", ".js", ".mjs")  # F12 here never goes to the language server


class DeclarationsWindow(LocationsWindow):
    """The places a reference resolves to, when there is more than one (an assets glob): Enter goes there."""

    EMPTY = _("(nothing found)")
    HINT = _("Enter open · Alt+Left back")

    def __init__(self, number: int = 0) -> None:
        super().__init__(_("Declarations"), number=number)

    def activate(self, index: int) -> None:
        self.app.remember_place()  # type: ignore[attr-defined]
        super().activate(index)


def handles(path: Path) -> bool:
    """F12 in this file is Turbodoo's own (a manifest may still pass it on to the language server)."""
    return path.suffix.lower() in NAVIGABLE or path.name in refs.MANIFESTS


def _lf_offset(text: str, row: int, column: int) -> int:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return sum(len(line) + 1 for line in lines[:row]) + column


async def go_to_reference(app, window) -> bool:
    """F12 on ``window``'s cursor. False when this is not a frontend reference and the language server
    should answer (a Python file); True when it was handled (gone there, listed, or a message given)."""
    path: Path = window.path
    if not handles(path):
        return False
    editor = window.editor
    text = editor.text
    offset = editor.document.get_index_from_location(editor.selection.end)
    reference = webrefs.reference_at(path.name, text, offset)
    if reference is None:
        if path.suffix.lower() == ".py":
            return False  # elsewhere in a manifest: the language server's
        app.notify(_("No XML id, template or file name under the cursor"), timeout=3)
        return True
    configured = app.effective_setup().addon_roots()
    roots = refs.addon_roots(app.folder, path, configured)

    def read(file: Path) -> str | None:
        return app.open_text(file.resolve())

    with app.busy(_("Looking for {value}...").format(value=reference.value)):
        result = await asyncio.to_thread(refs.resolve, reference, path, roots, read)
    if not result.targets:
        app.notify(result.message or _("{value} could not be resolved").format(value=reference.value),
                   severity="warning", timeout=4)
        return True
    app.remember_place(window)
    if len(result.targets) == 1:
        target = result.targets[0]
        opened = await app.open_file(target.path)
        if opened is not None:
            opened.editor.go_to(target.row, target.column, target.length)
            opened.editor.focus()
        return True
    show_targets(app, reference, result.targets)
    return True


def show_targets(app, reference: webrefs.Reference, targets: list[refs.Target]) -> None:
    """More than one place: the Declarations window lists them."""
    rows = [MessageItem(reference.value + " · " + ngettext("{n} place", "{n} places", len(targets)).format(
        n=len(targets)))]
    for target in targets:
        shown = target.path
        if app.folder is not None:
            try:
                shown = target.path.relative_to(app.folder)
            except ValueError:
                shown = Path(shown_path(target.path))
        text = app.open_text(target.path) or refs.read_file(target.path) or ""
        start = _lf_offset(text, target.row, target.column)
        line = text.replace("\r\n", "\n").split("\n")[target.row].strip() if target.length else ""
        label = f"{shown.as_posix()}:{target.row + 1}: {line}" if line else shown.as_posix()
        rows.append(MessageItem(label, target.path, start, start + target.length))
    results = next((w for w in app.windows() if isinstance(w, DeclarationsWindow)), None)
    if results is None:
        results = DeclarationsWindow(number=app.free_number())
        app.open_results_window(results)
    results.show(rows)
    app.raise_window(results)
    app.call_after_refresh(results.list.focus)
