# SPDX-License-Identifier: GPL-3.0-or-later
"""The editor: TurboFrame's ``CodeEditor`` and ``EditorWindow`` (``turboframe.ui.editor``), with what is
Turbodoo's own.

TurboFrame's editor is the one this module held (Borland's block selection over the syntax colours, Enter
keeping the indentation, the language server's diagnostics, completion, signature, documentation and hover,
git's and the debugger's gutter marks). Turbodoo says what its languages are:

- its suffixes (``LANGUAGES``: SCSS, OQL, and ``.po`` files as plain text);
- Python is the language the language server knows (completion, signatures, hovers, Ctrl+click), where a
  click on a line number toggles a breakpoint, and where a line ending in ``:`` indents the next one more;
- Ctrl+click follows Odoo's references in XML, HTML and JavaScript too (``turbodoo.tui.frontend``);
- QWeb in XML and HTML, and SCSS, are grammars of its own (``turbodoo.tui.grammars``).

``EditorWindow`` owns one file: the text it was read with (``saved_text``), the stamp of the file on disk, and
its editor. It is *dirty* while the editor's text differs from the saved one. Saving and closing go through the
app (``turboframe.ui.editing.EditorMixin``), which asks before losing changes or overwriting a file changed on
disk.
"""

from __future__ import annotations

from turboframe.i18n import N_
from turboframe.ui import editor as _tf
from turboframe.ui.editor import theme_name  # noqa: F401 (the palettes' editor themes: Options > Colors' tests)

from turbodoo.tui import grammars

LANGUAGES: dict[str, str | None] = {
    ".py": "python", ".xml": "xml", ".js": "javascript", ".css": "css", ".scss": "scss", ".json": "json",
    ".md": "markdown", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml", ".sql": "sql", ".sh": "bash",
    ".html": "html", ".htm": "html", ".rst": None, ".csv": None, ".po": None, ".pot": None, ".txt": None,
    ".oql": "oql"}
NAVIGABLE = frozenset({"xml", "html", "javascript"})  # Ctrl+click follows Odoo's references there


def language_for(path) -> str | None:
    """Textual's language for ``path``'s suffix, as Turbodoo names them (None: plain text)."""
    return _tf.language_for(path, LANGUAGES)


class CodeEditor(_tf.CodeEditor):
    """One file's text, highlighted, as a selectable Turbo Vision view: Turbodoo's languages."""

    LANGUAGES = LANGUAGES
    SMART_LANGUAGES = frozenset({"python", "oql"})  # Python: the language server; OQL: turbodoo.tui.oql
    NAVIGABLE = NAVIGABLE
    BREAKPOINT_LANGUAGES = frozenset({"python"})
    INDENT_AFTER = (":",)
    NO_COMPLETION = N_("Completion is for Python and OQL files that can be edited.")

    def register_languages(self) -> None:
        grammars.register(self)  # QWeb in XML and HTML, SCSS, OQL


class EditorWindow(_tf.EditorWindow):
    """An editor for one file of the open folder. The bottom border shows ``* 12:5`` (modified, line:column)."""

    EDITOR = CodeEditor
