# SPDX-License-Identifier: GPL-3.0-or-later
"""Colour themes: TurboFrame's (``turboframe.ui.themes``), with what is Turbodoo's own.

The palettes, the roles, the colours and their logic are TurboFrame's: this module re-exports them, so the
interface keeps saying ``themes.current()``, ``themes.THEMES`` and the rest. Turbodoo adds what is its own:

- its token kinds: the capture names of Textual's tree-sitter highlight queries (Python, XML, JavaScript,
  CSS, JSON, YAML, TOML, Markdown, SQL, Bash...), as the editor's TextArea receives them, each with its
  syntax role and attributes (TurboFrame registers only its diagnostics and diffs);
- the attributes they take on a monochrome (phosphor) theme;
- its CSS variables' prefix, ``$turbodoo-<role>``, kept beside TurboFrame's ``$tf-<role>``.
"""

from __future__ import annotations

from turboframe.ui import themes as _tf
from turboframe.ui.themes import *  # noqa: F401,F403 (the palettes, roles and functions the interface uses)

B = {"bold": True}  # as the token lines write it

_tf.add_css_alias("turbodoo")

# Syntax: token kind -> (foreground role, background role, attributes), in this order (a later line wins for
# a kind named twice: toml.type is a type).
_tf.token("keyword", "keyword", "keyword.function", "keyword.return", "keyword.operator", "conditional", "repeat",
          "exception", "include", "storageclass", "import", "media", "charset", "keyframes", "supports", "namespace",
          "preproc", "toml.type", "heading", "markup.heading", **B)
_tf.token("markup", "tag", "markup")
_tf.token("name", "tag.attribute", "attribute", "property", "css.property", "yaml.field", "field", "label",
          "function", "function.builtin", "function.method", "method", "constructor", "json.label")
_tf.token("builtin", "function.call", "method.call")
_tf.token("string", "string", "string.special", "string.special.symbol", "text.literal", "markup.raw", "inline_code")
_tf.token("comment", "string.documentation", italic=True)
_tf.token("string", "text.uri", "link.uri", "markup.link", underline=True)
_tf.token("special", "string.escape", "link.label", "embedded", "punctuation.special", "regex.operator")
_tf.token("comment", "comment")
_tf.token("number", "number", "float", "toml.datetime")
_tf.token("constant", "constant", "boolean", "json.null")
_tf.token("constant", "constant.builtin", **B)
_tf.token("type", "type", "type.builtin", "type.definition", "type.qualifier", "class", "type.class", "toml.type")
_tf.token("variable", "variable", "parameter")
_tf.token("variable", "variable.builtin", **B)
_tf.token("operator", "operator")
_tf.token("punct", "punctuation.bracket", "punctuation.delimiter", "tag.delimiter", "list.marker", "heading.marker",
          "regex.punctuation.bracket")
_tf.token("error", "error", "html.end_tag_error", "toml.error", bg="error-bg")

_tf.PHOSPHOR_ATTRS.update({"comment": {"italic": True}, "string.documentation": {"italic": True}})
