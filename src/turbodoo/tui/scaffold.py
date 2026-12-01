# SPDX-License-Identifier: GPL-3.0-or-later
"""File > New Odoo module: the wizard, the preview of every file, and the module opened for editing.

The files come from ``turbodoo.core.odoo_scaffold`` (what they say) and are written by
``turbodoo.services.scaffold`` (where, never over anything): this module only asks and shows.

1. ``ModuleDialog``: the addons folder, the Odoo series (19 or 20), the technical and display names, the
   dependencies, the author, and optionally a first model (its name, description, and views with an action
   and menus). Preview checks it all, the folder too, before anything is shown.
2. ``PreviewDialog``: the files that will be created, each one's text as it will be written. Generate
   writes them; Back returns to the wizard with what was typed.
3. The Explorer shows the new module; its views and model are open in editors, the model in front.
"""

from __future__ import annotations

from pathlib import Path

from rich.segment import Segment
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.strip import Strip
from textual.widgets import Static
from textual_vision.button import Button
from textual_vision.cluster import CheckBoxes, RadioButtons
from textual_vision.constants import Command
from textual_vision.input_line import InputLine
from textual_vision.label import Label
from textual_vision.list_box import ListBox
from turboframe.ui.windows import WheelList

from turbodoo.core import odoo_scaffold as gen
from turbodoo.i18n import _
from turbodoo.services import scaffold
from turbodoo.tui.dialogs import CM_BROWSE, Dialog, browse_into, information, shown_path
from turbodoo.tui.editor import CodeEditor, language_for

CM_NEW_MODULE = Command.USER + 330
CM_GENERATE = Command.USER + 331
CM_BACK = Command.USER + 332


def _line(text: str = "") -> InputLine:
    line = InputLine(max_len=1024)
    line.data = text
    return line


class ModuleDialog(Dialog):
    """What the module is. ``spec``, ``files`` and ``planned`` hold it once Preview accepted it."""

    DEFAULT_CSS = """
    ModuleDialog { width: 78; height: 26; }
    ModuleDialog InputLine { width: 1fr; }
    ModuleDialog .dlg-hint { color: $text-muted; background: $surface; height: 3; margin-top: 1; }
    """

    def __init__(self, root: Path, base: Path, values: dict[str, str] | None = None) -> None:
        super().__init__(title=_("New Odoo module"))
        v = values or {}
        self.base = base
        self.root_line = _line(v.get("root", shown_path(root)))  # ~ as a shell shows it; valid() expands it
        self.series = RadioButtons([_("Odoo 1~9~"), _("Odoo ~2~0")], columns=2)
        self.series.value = 1 << gen.SERIES.index(v.get("series", gen.SERIES[0]))
        self.name_line = _line(v.get("name", ""))
        self.title_line = _line(v.get("title", ""))
        self.depends_line = _line(v.get("depends", "base"))
        self.author_line = _line(v.get("author", ""))
        self.model_line = _line(v.get("model", ""))
        self.model_title_line = _line(v.get("model_title", ""))
        self.views = CheckBoxes([_("~V~iews (list, form, search), action and menus for the model")])
        self.views.value = 1 if v.get("views", "1") == "1" else 0
        self.hint = Static(_("Nothing is written before the preview's Generate."), classes="dlg-hint", markup=False)
        self.spec: gen.ModuleSpec | None = None
        self.files: list[gen.GeneratedFile] = []
        self.planned: scaffold.Planned | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("~A~ddons folder (the module is created in it)"), link=self.root_line)
        yield self.root_line
        yield Label(_("Odoo ~s~eries"), link=self.series)
        yield self.series
        yield Label(_("~T~echnical name (folder and -i name: my_module)"), link=self.name_line)
        yield self.name_line
        yield Label(_("~D~isplay name"), link=self.title_line)
        yield self.title_line
        yield Label(_("De~p~endencies (comma or space separated)"), link=self.depends_line)
        yield self.depends_line
        yield Label(_("Aut~h~or"), link=self.author_line)
        yield self.author_line
        yield Label(_("Initial ~m~odel (optional: library.book)"), link=self.model_line)
        yield self.model_line
        yield Label(_("Model d~e~scription (optional: from the name)"), link=self.model_title_line)
        yield self.model_title_line
        yield self.views
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~P~review"), Command.OK, is_default=True, id="ok")
            yield Button(_("~B~rowse..."), CM_BROWSE, id="browse")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def values(self) -> dict[str, str]:
        """What was typed, to fill the dialog again after the preview's Back."""
        return {"root": self.root_line.data, "series": self.series_value(), "name": self.name_line.data,
                "title": self.title_line.data, "depends": self.depends_line.data, "author": self.author_line.data,
                "model": self.model_line.data, "model_title": self.model_title_line.data,
                "views": "1" if self.views.value & 1 else "0"}

    def series_value(self) -> str:
        return gen.SERIES[1] if self.series.value & 2 else gen.SERIES[0]

    def on_command_message(self, message) -> None:
        if message.command == CM_BROWSE:
            message.stop()
            message.prevent_default()
            self.run_worker(browse_into(self, self.root_line, _("Addons folder"), "*", self.base, folders=True),
                            exclusive=True)

    def problem(self, text: str) -> bool:
        self.hint.update(text)
        self.app.bell()
        return False

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        text = self.root_line.data.strip()
        if not text:
            return self.problem(_("Choose the addons folder."))
        root = Path(text).expanduser()
        root = root if root.is_absolute() else self.base / root
        spec = gen.ModuleSpec(name=self.name_line.data.strip(), title=self.title_line.data.strip(),
                              series=self.series_value(), depends=gen.parse_depends(self.depends_line.data),
                              model=self.model_line.data.strip(), model_title=self.model_title_line.data.strip(),
                              views=bool(self.views.value & 1), author=self.author_line.data.strip())
        try:
            files = gen.module_files(spec)
            planned = scaffold.plan(root, files)
        except (gen.SpecProblem, scaffold.ScaffoldError) as exc:
            return self.problem(str(exc))
        self.spec, self.files, self.planned = spec, files, planned
        return True


class PreviewList(WheelList, ListBox):
    """The files to create; the one under the bar is shown beside it."""

    DEFAULT_CSS = """
    PreviewList { background: $turbodoo-list-bg; width: 34; height: 1fr; }
    PreviewList > .list-viewer--normal { color: $turbodoo-list-text; background: $turbodoo-list-bg; }
    PreviewList > .list-viewer--focused { color: $turbodoo-list-focused; background: $turbodoo-list-focused-bg; }
    """
    can_focus = True

    def __init__(self, dialog: "PreviewDialog", items: list[str]) -> None:
        super().__init__(items)
        self._dialog = dialog

    def focus_item(self, item: int) -> None:
        super().focus_item(item)
        self._dialog.show_file(self.focused)

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        item = self.top_item + y
        style = self.get_component_rich_style("list-viewer--focused" if item == self.focused
                                              else "list-viewer--normal")
        text = (" " + self.get_text(item))[:width].ljust(width) if 0 <= item < self.range else " " * width
        return Strip([Segment(text, style)], width)

    def on_click(self, event: events.Click) -> None:
        self._dialog.show_file(self.focused)


class PreviewDialog(Dialog):
    """Every file exactly as Generate writes it. Generate, Back (to the wizard) or Cancel."""

    DEFAULT_CSS = """
    PreviewDialog { width: 110; height: 34; }
    PreviewDialog .scaffold-panes { height: 1fr; }
    PreviewDialog CodeEditor { width: 1fr; height: 1fr; }
    PreviewDialog .dlg-text { height: 2; }
    """

    def __init__(self, planned: scaffold.Planned, files: list[gen.GeneratedFile]) -> None:
        super().__init__(title=_("New Odoo module: preview"))
        self.planned = planned
        self.files = files
        self.paths = [f.path.split("/", 1)[1] for f in files]
        self.list = PreviewList(self, self.paths)
        self.view = CodeEditor(files[0].text, path=Path(files[0].path), read_only=True)

    def compose_content(self) -> ComposeResult:
        yield Static(_("{count} new files in {folder}: nothing there is replaced.").format(
            count=len(self.files), folder=shown_path(self.planned.module)), classes="dlg-text", markup=False)
        with Horizontal(classes="scaffold-panes"):
            yield self.list
            yield self.view
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~G~enerate"), CM_GENERATE, is_default=True, id="generate")
            yield Button(_("~B~ack"), CM_BACK, id="back")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.list.focus)

    def show_file(self, index: int) -> None:
        if not 0 <= index < len(self.files):
            return
        item = self.files[index]
        self.view.language = self.view.usable_language(language_for(Path(item.path)))
        self.view.load_text(item.text)
        self.view.scroll_home(animate=False)

    def on_command_message(self, message) -> None:
        if message.command in (CM_GENERATE, CM_BACK):
            message.stop()
            message.prevent_default()
            self.end_modal(message.command)


def _to_open(paths: list[Path]) -> list[Path]:
    """The files to edit, in the order they are opened: the views, then the model's Python (the last one opened
    is in front); the manifest when there is no model."""
    picked = [p for p in paths if p.parent.name == "views"]
    picked += [p for p in paths if p.parent.name == "models" and p.name != "__init__.py"]
    return picked or [p for p in paths if p.name == "__manifest__.py"]


class ScaffoldMixin:
    """File > New Odoo module (mixed into the app)."""

    def scaffold_root(self) -> Path:
        """Where a new module goes by default: the open folder (the addons folder of a module opened alone)."""
        folder = self.folder or Path.cwd()  # type: ignore[attr-defined]
        return folder.parent if (folder / "__manifest__.py").is_file() else folder

    async def new_module(self) -> list[Path]:
        values: dict[str, str] | None = None
        while True:
            dialog = ModuleDialog(self.scaffold_root(), self.folder or Path.cwd(), values)  # type: ignore[attr-defined]
            if await self.run_dialog(dialog) != Command.OK or dialog.planned is None:  # type: ignore[attr-defined]
                return []
            values = dialog.values()
            preview = PreviewDialog(dialog.planned, dialog.files)
            answer = await self.run_dialog(preview)  # type: ignore[attr-defined]
            if answer == CM_BACK:
                continue
            if answer != CM_GENERATE:
                return []
            break
        try:  # planned again: the folder may have changed while the preview was open
            written = scaffold.write(scaffold.plan(dialog.planned.root, dialog.files))
        except scaffold.ScaffoldError as exc:
            await self.run_dialog(information(_("New Odoo module"), str(exc)))  # type: ignore[attr-defined]
            return []
        await self.show_new_module(dialog.planned, written)
        self.notify(_("{name}: {count} files created").format(name=dialog.planned.module.name,  # type: ignore[attr-defined]
                                                              count=len(written)), timeout=4)
        return written

    async def show_new_module(self, planned: scaffold.Planned, written: list[Path]) -> None:
        folder = self.folder  # type: ignore[attr-defined]
        if folder is None or not (planned.root == folder or folder in planned.root.parents):
            await self.open_folder(planned.root)  # type: ignore[attr-defined]  # outside it: the Explorer moves there
        explorer = self.explorer()  # type: ignore[attr-defined]
        if explorer is not None:
            await explorer.explorer_tree.reload()
            await explorer.explorer_tree.reveal(planned.module / "__manifest__.py")
        for path in _to_open(written):
            await self.open_file(path)  # type: ignore[attr-defined]
