# SPDX-License-Identifier: GPL-3.0-or-later
"""The editor's grammars beyond Textual's own: QWeb in XML and HTML, SCSS on the CSS grammar, OQL on SQL's.

Textual's ``textual[syntax]`` ships tree-sitter grammars for XML, HTML,
JavaScript and CSS, but none for SCSS. These are increments on its highlight
queries, registered on each editor:

* XML and HTML: QWeb's ``<t>`` element and its ``t-*`` directives (``t-if``,
  ``t-foreach``, ``t-call``...) in the keywords' colour, the other tags and
  attributes as before.
* SCSS (``scss``): the CSS grammar, which does not know ``$variables``,
  ``//`` comments, ``#{}`` interpolation or ``%placeholders``. Its error nodes
  are therefore not painted as errors (a valid SCSS file would show red
  everywhere); ``$variables`` inside them take the variables' colour.
* OQL (``oql``, docs/architecture/oql.md): SQL's grammar and colours. What SQL does not know (``CHILD_OF``,
  ``=ILIKE``) is not painted as an error: OQL's own problems are underlined by ``turbodoo.tui.oql``.

Without tree-sitter (``textual[syntax]`` not installed) nothing is registered
and the editor shows plain text, as before.
"""

from __future__ import annotations

from textual._tree_sitter import get_language
from textual.widgets import TextArea

QWEB_DIRECTIVE = r'"^t-"'

# (the query's text, the patterns it becomes): QWeb's element and directives apart from the rest
_XML_EDITS = (
    ("(STag (Name) @tag)", '((STag (Name) @tag) (#not-eq? @tag "t"))\n((STag (Name) @keyword) (#eq? @keyword "t"))'),
    ("(ETag (Name) @tag)", '((ETag (Name) @tag) (#not-eq? @tag "t"))\n((ETag (Name) @keyword) (#eq? @keyword "t"))'),
    ("(EmptyElemTag (Name) @tag)",
     '((EmptyElemTag (Name) @tag) (#not-eq? @tag "t"))\n((EmptyElemTag (Name) @keyword) (#eq? @keyword "t"))'),
    ("(Attribute (Name) @property)",
     f"((Attribute (Name) @property) (#not-match? @property {QWEB_DIRECTIVE}))\n"
     f"((Attribute (Name) @keyword) (#match? @keyword {QWEB_DIRECTIVE}))"),
)
_HTML_EDITS = (
    ("(tag_name) @tag", '((tag_name) @tag (#not-eq? @tag "t"))\n((tag_name) @keyword (#eq? @keyword "t"))'),
    ("(attribute_name) @tag.attribute",
     f"((attribute_name) @tag.attribute (#not-match? @tag.attribute {QWEB_DIRECTIVE}))\n"
     f"((attribute_name) @keyword (#match? @keyword {QWEB_DIRECTIVE}))"),
)
_SCSS_EXTRA = r"""
(js_comment) @comment
((ERROR) @variable (#match? @variable "^[$][-_A-Za-z0-9]+$"))
(ERROR (identifier) @css.property)
"""

_queries: dict[str, str] = {}


def _edited(query: str, edits: tuple[tuple[str, str], ...]) -> str:
    """``query`` with each pattern replaced; a pattern Textual no longer has is left alone (no QWeb colours
    for it rather than a broken query)."""
    for old, new in edits:
        if old in query:
            query = query.replace(old, new, 1)
    return query


def queries() -> dict[str, str]:
    """The highlight queries Turbodoo changes or adds, by language name (made once)."""
    if not _queries:
        builtin = TextArea._get_builtin_highlight_query
        xml, html, css = builtin("xml"), builtin("html"), builtin("css")
        if xml:
            _queries["xml"] = _edited(xml, _XML_EDITS)
        if html:
            _queries["html"] = _edited(html, _HTML_EDITS)
        if css:
            _queries["scss"] = css.replace("(ERROR) @error", "") + _SCSS_EXTRA
        sql = builtin("sql")
        if sql:
            _queries["oql"] = sql.replace("(ERROR) @error", "")
    return _queries


def register(editor: TextArea) -> None:
    """Teach ``editor`` QWeb's colours and the ``scss`` and ``oql`` languages (before its language is set)."""
    for name, query in queries().items():
        language = get_language({"scss": "css", "oql": "sql"}.get(name, name))
        if language is not None:
            editor.register_language(name, language, query)
