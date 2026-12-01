# SPDX-License-Identifier: GPL-3.0-or-later
"""Add model to module and Add fields: the dialogs, the preview of the changes as a diff, and Apply.

What changes comes from ``turbodoo.core.odoo_edit`` (minimal edits computed from the files' text) and is
written by ``turbodoo.services.rad`` (only if each file is still what was previewed): this module asks,
shows and refreshes the editors.

1. ``ModelDialog``: the module folder, a new model (``_name``) or an extension (``_inherit``, with Models...
   listing the ones the dependencies declare), its description, views with an action and a menu.
   ``FieldsDialog``: the class, then one field after another (type, label, comodel and inverse,
   selection values, related path or compute dependencies), and whether the views get them too.
2. ``ChangesDialog``: every file as a unified diff (new files whole) and what was left alone. Apply writes;
   Back returns to the dialog with what was typed.
3. Open editors of the edited files show the new text; a file with unsaved changes stops the Apply.
"""

from __future__ import annotations

import asyncio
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

from turbodoo.core import odoo_edit as edit
from turbodoo.core import odoo_scaffold as gen
from turbodoo.i18n import _
from turbodoo.services import rad
from turbodoo.services.files import FileProblem, read_source
from turbodoo.tui.dialogs import CM_BROWSE, Dialog, DialogScreen, FileDialog, browse_into, information, shown_path
from turbodoo.tui.git import DiffView  # TurboFrame's, set up with Turbodoo's preferences and colours

CM_ADD_MODEL = Command.USER + 333
CM_ADD_FIELDS = Command.USER + 334
CM_APPLY = Command.USER + 335
CM_PICK_MODEL = Command.USER + 336
CM_ADD_FIELD = Command.USER + 337
CM_RAD_BACK = Command.USER + 338

TYPE_LABELS = list(edit.TYPES)  # no hotkeys: the labels around them have the letters


def _line(text: str = "") -> InputLine:
    line = InputLine(max_len=1024)
    line.data = text
    return line


class _RadDialog(Dialog):
    def problem(self, text: str) -> bool:
        self.hint.update(text)  # type: ignore[attr-defined]
        self.app.bell()
        return False


class ModelDialog(_RadDialog):
    """Which model, in which module. ``module``, ``files`` and ``plan`` hold it once Preview accepted it."""

    DEFAULT_CSS = """
    ModelDialog { width: 78; height: 23; }
    ModelDialog InputLine { width: 1fr; }
    ModelDialog .dlg-hint { color: $text-muted; background: $surface; height: 3; margin-top: 1; }
    """

    def __init__(self, module: Path | None, base: Path, roots: list[Path], values: dict[str, str] | None = None) -> None:
        super().__init__(title=_("Add model to module"))
        v = values or {}
        self.base = base
        self.roots = roots
        self.module_line = _line(v.get("module", shown_path(module) if module else ""))
        self.series = RadioButtons([_("Odoo 1~9~"), _("Odoo ~2~0")], columns=2)
        self.series.value = 1 << gen.SERIES.index(v.get("series", gen.SERIES[0]))
        self.kind = RadioButtons([_("~N~ew model (_name)"), _("~E~xtension (_inherit)")], columns=2)
        self.kind.value = 2 if v.get("inherit") == "1" else 1
        self.model_line = _line(v.get("model", ""))
        self.title_line = _line(v.get("title", ""))
        self.views = CheckBoxes([_("~V~iews (list, form, search), action and menu (a new model)")])
        self.views.value = 1 if v.get("views", "1") == "1" else 0
        self.hint = Static(_("The series is the manifest's when its version says (19.0.x.y.z). "
                             "Nothing is written before the preview's Apply."), classes="dlg-hint", markup=False)
        self.module: Path | None = None
        self.files: dict[str, str] = {}
        self.plan: edit.Plan | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("~M~odule folder"), link=self.module_line)
        yield self.module_line
        yield Label(_("Odoo ~s~eries (when the manifest's version does not say)"), link=self.series)
        yield self.series
        yield self.kind
        yield Label(_("Mo~d~el (library.author, or the one extended: res.partner)"), link=self.model_line)
        yield self.model_line
        yield Label(_("Descr~i~ption (a new model; optional: from the name)"), link=self.title_line)
        yield self.title_line
        yield self.views
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~P~review"), Command.OK, is_default=True, id="ok")
            yield Button(_("Mode~l~s..."), CM_PICK_MODEL, id="models")
            yield Button(_("~B~rowse..."), CM_BROWSE, id="browse")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def values(self) -> dict[str, str]:
        return {"module": self.module_line.data, "series": self.series_value(), "model": self.model_line.data,
                "title": self.title_line.data, "inherit": "1" if self.kind.value & 2 else "0",
                "views": "1" if self.views.value & 1 else "0"}

    def series_value(self) -> str:
        return gen.SERIES[1] if self.series.value & 2 else gen.SERIES[0]

    def chosen_module(self) -> Path | None:
        text = self.module_line.data.strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return rad.module_of(path if path.is_absolute() else self.base / path)

    def on_command_message(self, message) -> None:
        if message.command == CM_BROWSE:
            message.stop()
            message.prevent_default()
            self.run_worker(browse_into(self, self.module_line, _("Module folder"), "*", self.base, folders=True),
                            exclusive=True)
        elif message.command == CM_PICK_MODEL:
            message.stop()
            message.prevent_default()
            self.run_worker(self.pick_model(), exclusive=True)

    async def pick_model(self) -> None:
        module = self.chosen_module()
        if module is None:
            self.problem(_("Choose the module folder first: its dependencies have the models."))
            return
        models = await asyncio.to_thread(rad.depends_models, module, self.roots)
        if not models:
            self.problem(_("No models found in the dependencies' folders (Options > Python and Odoo gives "
                           "the addons): type the model's name."))
            return
        picker = PickDialog(_("Models of the dependencies"), models)
        if await self.app.push_screen_wait(DialogScreen(picker)) == Command.OK and picker.chosen:
            self.model_line.data = picker.chosen
            self.model_line._cursor_pos = len(picker.chosen)
            self.model_line.refresh()
            self.kind.value = 2

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        module = self.chosen_module()
        if module is None:
            return self.problem(_("Choose a module folder: one with a __manifest__.py."))
        try:
            files = rad.read_module(module)
            series = edit.series_of(files[edit.MANIFEST]) or self.series_value()
            spec = edit.ModelSpec(model=self.model_line.data.strip(), inherit=bool(self.kind.value & 2),
                                  title=self.title_line.data.strip(), views=bool(self.views.value & 1))
            plan = edit.add_model(files, spec, series)
        except (rad.RadError, edit.EditRefused) as exc:
            return self.problem(str(exc))
        self.module, self.files, self.plan = module, files, plan
        return True


class PickList(WheelList, ListBox):
    DEFAULT_CSS = """
    PickList { background: $turbodoo-list-bg; height: 1fr; }
    PickList > .list-viewer--normal { color: $turbodoo-list-text; background: $turbodoo-list-bg; }
    PickList > .list-viewer--focused { color: $turbodoo-list-focused; background: $turbodoo-list-focused-bg; }
    """
    can_focus = True

    def __init__(self, dialog: "PickDialog", items: list[str]) -> None:
        super().__init__(items)
        self._dialog = dialog

    def select_item(self, item: int) -> None:
        self._dialog.end_modal(Command.OK)

    def on_click(self, event: events.Click) -> None:
        if event.chain >= 2:
            self.select_item(self.focused)

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        item = self.top_item + y
        style = self.get_component_rich_style("list-viewer--focused" if item == self.focused
                                              else "list-viewer--normal")
        text = (" " + self.get_text(item))[:width].ljust(width) if 0 <= item < self.range else " " * width
        return Strip([Segment(text, style)], width)


class PickDialog(Dialog):
    """One of a list (Enter or a double click). ``chosen`` holds it."""

    DEFAULT_CSS = """
    PickDialog { width: 56; height: 22; }
    """

    def __init__(self, title: str, items: list[str]) -> None:
        super().__init__(title=title)
        self.items = items
        self.list = PickList(self, items)
        self.chosen: str | None = None

    def compose_content(self) -> ComposeResult:
        yield self.list
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~O~K"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.call_after_refresh(self.list.focus)

    def valid(self, command: Command) -> bool:
        if command == Command.OK and 0 <= self.list.focused < len(self.items):
            self.chosen = self.items[self.list.focused]
        return True


class FieldsDialog(_RadDialog):
    """Fields for one class of a model's file: each one typed, then Add field (Preview adds the one typed)."""

    DEFAULT_CSS = """
    FieldsDialog { width: 84; height: 33; }
    FieldsDialog InputLine { width: 1fr; }
    FieldsDialog .rad-row { height: 1; }
    FieldsDialog .rad-row Label { width: auto; margin-right: 1; }
    FieldsDialog .rad-row InputLine { margin-right: 2; }
    FieldsDialog .rad-fields { color: $text; background: $surface; height: 3; }
    FieldsDialog .dlg-hint { color: $text-muted; background: $surface; height: 2; }
    """

    def __init__(self, module: Path, path: str, classes: list[edit.ModelClass], files: dict[str, str],
                 chosen: str | None = None, specs: list[edit.FieldSpec] | None = None,
                 views: bool = True) -> None:
        super().__init__(title=_("Add fields: {path}").format(path=path))
        self.module, self.path, self.models, self.files = module, path, classes, files
        self.class_buttons = RadioButtons([f"{c.name} ({c.model})" for c in classes], columns=1)
        index = next((i for i, c in enumerate(classes) if c.name == chosen), 0)
        self.class_buttons.value = 1 << index
        self.name_line = _line()
        self.label_line = _line()
        self.type = RadioButtons(TYPE_LABELS, columns=4)
        self.type.value = 1
        self.mode = RadioButtons([_("Stored value"), _("Related"), _("Computed")], columns=3)
        self.mode.value = 1
        self.comodel_line = _line()
        self.inverse_line = _line()
        self.selection_line = _line()
        self.path_line = _line()
        self.options = CheckBoxes([_("Re~q~uired"), _("Add to the ~f~orm and list views when they are found")])
        self.options.value = 2 if views else 0
        self.specs: list[edit.FieldSpec] = list(specs or [])
        self.added = Static("", classes="rad-fields", markup=False)
        self.hint = Static(_("Add field keeps it for the preview and empties the form for the next one."),
                           classes="dlg-hint", markup=False)
        self.plan: edit.Plan | None = None

    def compose_content(self) -> ComposeResult:
        yield Label(_("C~l~ass"), link=self.class_buttons)
        yield self.class_buttons
        with Horizontal(classes="rad-row"):
            yield Label(_("~N~ame"), link=self.name_line)
            yield self.name_line
            yield Label(_("La~b~el"), link=self.label_line)
            yield self.label_line
        yield Label(_("~T~ype"), link=self.type)
        yield self.type
        yield self.mode
        yield Label(_("Co~m~odel (relations: res.partner)"), link=self.comodel_line)
        yield self.comodel_line
        yield Label(_("~I~nverse field (One2many: order_id)"), link=self.inverse_line)
        yield self.inverse_line
        yield Label(_("Selection ~k~eys (draft:Draft, done:Done)"), link=self.selection_line)
        yield self.selection_line
        yield Label(_("Related pat~h~, or compute dependencies (partner_id.name)"), link=self.path_line)
        yield self.path_line
        yield self.options
        yield self.added
        yield self.hint
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~A~dd field"), CM_ADD_FIELD, id="add")
            yield Button(_("~P~review"), Command.OK, is_default=True, id="ok")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.show_added()

    def chosen_class(self) -> edit.ModelClass:
        index = max(0, self.class_buttons.value.bit_length() - 1)
        return self.models[min(index, len(self.models) - 1)]

    def show_added(self) -> None:
        if self.specs:
            self.added.update(_("To add: ") + ", ".join(f"{s.name} ({s.type}{'' if s.mode == 'plain' else ', ' + s.mode})"
                                                       for s in self.specs))
        else:
            self.added.update(_("No field added yet."))

    def typed(self) -> edit.FieldSpec | None:
        """The field in the form; None when its name is empty. ``EditRefused`` when it cannot be a field."""
        name = self.name_line.data.strip()
        if not name:
            return None
        kind = edit.TYPES[max(0, self.type.value.bit_length() - 1)]
        mode = edit.MODES[max(0, self.mode.value.bit_length() - 1)]
        detail = self.path_line.data.strip()
        spec = edit.FieldSpec(name=name, type=kind, label=self.label_line.data.strip(),
                              comodel=self.comodel_line.data.strip(), inverse=self.inverse_line.data.strip(),
                              selection=edit.parse_selection(self.selection_line.data), mode=mode,
                              related=detail if mode == "related" else "",
                              depends=edit.parse_paths(detail) if mode == "computed" else (),
                              required=bool(self.options.value & 1))
        problem = edit.field_problem(spec)
        if problem is None and name in {s.name for s in self.specs}:
            problem = _("{name} is already in the list.").format(name=name)
        if problem:
            raise edit.EditRefused(problem)
        return spec

    def add_typed(self) -> bool:
        try:
            spec = self.typed()
        except edit.EditRefused as exc:
            return self.problem(str(exc))
        if spec is None:
            return self.problem(_("Type the field's name."))
        self.specs.append(spec)
        for line in (self.name_line, self.label_line, self.comodel_line, self.inverse_line, self.selection_line,
                     self.path_line):
            line.data = ""
            line._cursor_pos = 0
            line.refresh()
        self.show_added()
        self.hint.update(_("{name} kept. Type the next one, or Preview.").format(name=spec.name))
        # after the button's own focus change (Alt+A focuses Add field): Enter then means Preview, not Add again
        self.call_after_refresh(self.name_line.focus)
        return True

    def on_command_message(self, message) -> None:
        if message.command == CM_ADD_FIELD:
            message.stop()
            message.prevent_default()
            self.add_typed()

    def valid(self, command: Command) -> bool:
        if command != Command.OK:
            return True
        if self.name_line.data.strip() and not self.add_typed():
            return False
        if not self.specs:
            return self.problem(_("Type a field, then Add field or Preview."))
        model = self.chosen_class()
        try:
            self.plan = edit.add_fields(self.files, self.path, model.name, self.specs,
                                        views=bool(self.options.value & 2))
        except edit.EditRefused as exc:
            return self.problem(str(exc))
        return True


class ChangesDialog(Dialog):
    """The plan as a diff: what each file becomes. Apply, Back (to the dialog) or Cancel."""

    DEFAULT_CSS = """
    ChangesDialog { width: 120; height: 38; }
    ChangesDialog DiffView { height: 1fr; }
    ChangesDialog .dlg-text { height: auto; max-height: 5; }
    """

    def __init__(self, title: str, module: Path, plan: edit.Plan) -> None:
        super().__init__(title=title)
        self.module = module
        self.plan = plan
        self.view = DiffView()
        edited = sum(1 for c in plan.changes if c.before is not None)
        lines = [_("{edited} files changed and {new} new in {folder}; only Apply writes, and only files still "
                   "as shown here.").format(edited=edited, new=len(plan.changes) - edited,
                                            folder=shown_path(module))]
        lines += [f"· {note}" for note in plan.notes]
        self.text = "\n".join(lines)

    def compose_content(self) -> ComposeResult:
        yield Static(self.text, classes="dlg-text", markup=False)
        yield self.view
        with Horizontal(classes="dlg-buttons"):
            yield Button(_("~A~pply"), CM_APPLY, is_default=True, id="apply")
            yield Button(_("~B~ack"), CM_RAD_BACK, id="back")
            yield Button(_("Cancel"), Command.CANCEL, id="cancel")

    def on_mount(self) -> None:
        self.view.show(edit.diff_text(self.plan))
        self.call_after_refresh(self.view.focus)

    def on_command_message(self, message) -> None:
        if message.command in (CM_APPLY, CM_RAD_BACK):
            message.stop()
            message.prevent_default()
            self.end_modal(message.command)


class RadMixin:
    """Add model to module, Add fields (mixed into the app)."""

    def rad_place(self) -> Path | None:
        """Where the developer is: the Explorer's selection when it has the focus, else the editor's file."""
        explorer = self.explorer()  # type: ignore[attr-defined]
        editor = self.active_editor()  # type: ignore[attr-defined]
        if explorer is not None and explorer.explorer_tree.has_focus and explorer.explorer_tree.selected_path:
            return explorer.explorer_tree.selected_path
        if editor is not None:
            return editor.path
        if explorer is not None and explorer.explorer_tree.selected_path:
            return explorer.explorer_tree.selected_path
        return self.folder  # type: ignore[attr-defined]

    def rad_roots(self) -> list[Path]:
        setup = getattr(self, "python_setup", None)
        try:
            return setup.addon_roots() if setup is not None else []
        except OSError:
            return []

    async def add_model(self, place: Path | None = None) -> list[Path]:
        place = place or self.rad_place()
        module = rad.module_of(place) if place is not None else None
        values: dict[str, str] | None = None
        while True:
            dialog = ModelDialog(module, self.folder or Path.cwd(), self.rad_roots(), values)  # type: ignore[attr-defined]
            if await self.run_dialog(dialog) != Command.OK or dialog.plan is None:  # type: ignore[attr-defined]
                return []
            values = dialog.values()
            module = dialog.module
            answer = await self.run_dialog(ChangesDialog(_("Add model: preview"), dialog.module, dialog.plan))  # type: ignore[attr-defined]
            if answer == CM_RAD_BACK:
                continue
            if answer != CM_APPLY:
                return []
            written = await self.rad_apply(dialog.module, dialog.plan, _("Add model to module"))
            if written:
                new = [p for p in written if p.parent.name == "models" and p.name != "__init__.py"]
                for path in new:
                    await self.open_file(path)  # type: ignore[attr-defined]
            return written

    async def add_fields(self, place: Path | None = None, class_name: str | None = None) -> list[Path]:
        place = place or self.rad_place()
        if place is not None and place.is_dir():
            place = None
        if place is None or place.suffix != ".py":
            start = place.parent if place is not None else (self.folder or Path.cwd())  # type: ignore[attr-defined]
            chooser = FileDialog(_("Model file"), start, pattern="*.py")
            if await self.run_dialog(chooser) != Command.OK or chooser.chosen is None:  # type: ignore[attr-defined]
                return []
            place = chooser.chosen
        module = rad.module_of(place)
        title = _("Add fields")
        if module is None:
            await self.run_dialog(information(title, _("{name} is not in an Odoo module (no __manifest__.py "  # type: ignore[attr-defined]
                                                       "above it).").format(name=place.name)))
            return []
        try:
            files = rad.read_module(module)
        except rad.RadError as exc:
            await self.run_dialog(information(title, str(exc)))  # type: ignore[attr-defined]
            return []
        path = place.resolve().relative_to(module.resolve()).as_posix()
        classes = [c for c in edit.model_classes(files) if c.path == path]
        if not classes:
            await self.run_dialog(information(title, _("{path} has no model class (with _name or _inherit) at "  # type: ignore[attr-defined]
                                                       "module level.").format(path=path)))
            return []
        specs: list[edit.FieldSpec] = []
        views = True
        while True:
            dialog = FieldsDialog(module, path, classes, files, class_name, specs, views)
            if await self.run_dialog(dialog) != Command.OK or dialog.plan is None:  # type: ignore[attr-defined]
                return []
            specs, views, class_name = dialog.specs, bool(dialog.options.value & 2), dialog.chosen_class().name
            answer = await self.run_dialog(ChangesDialog(_("Add fields: preview"), module, dialog.plan))  # type: ignore[attr-defined]
            if answer == CM_RAD_BACK:
                continue
            if answer != CM_APPLY:
                return []
            return await self.rad_apply(module, dialog.plan, title)

    async def rad_apply(self, module: Path, plan: edit.Plan, title: str) -> list[Path]:
        root = module.resolve()
        for change in plan.changes:
            window = self.editor_for(root / change.path)  # type: ignore[attr-defined]
            if window is not None and window.dirty:
                await self.run_dialog(information(title, _("{name} has unsaved changes in its editor: save or "  # type: ignore[attr-defined]
                                                           "close it, then preview again. Nothing was written.")
                                                  .format(name=change.path)))
                return []
        try:
            written = await asyncio.to_thread(rad.apply, root, plan)
        except rad.RadError as exc:
            await self.run_dialog(information(title, str(exc)))  # type: ignore[attr-defined]
            return []
        for path in written:
            window = self.editor_for(path)  # type: ignore[attr-defined]
            if window is None:
                continue
            try:
                source = read_source(path)
            except FileProblem:
                continue
            window.editor.load_text(source.text)
            window.saved(source)
            self.lsp_changed(window)  # type: ignore[attr-defined]
        explorer = self.explorer()  # type: ignore[attr-defined]
        if explorer is not None:
            await explorer.explorer_tree.reload()
            for path in written:
                explorer.explorer_tree.refresh_members(path)
        self.refresh_git_state()  # type: ignore[attr-defined]
        self.notify(_("{name}: {count} files written").format(name=module.name, count=len(written)),  # type: ignore[attr-defined]
                    timeout=4)
        return written
