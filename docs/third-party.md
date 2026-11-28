# Third-party provenance

Code adapted from other projects, file by file. Each file listed here also
carries the same provenance in its header, next to its
`SPDX-License-Identifier`. This list repeats those headers and does not
replace them. The policy is in
[docs/architecture/reuse-study.md, 6.2](architecture/reuse-study.md#62-licensing-and-attribution-review-decision).

## Divide

[divengine/divide](https://github.com/divengine/divide), GPL-3.0-or-later
(declared in its `pyproject.toml`). Divide's files name no copyright holder,
so none is stated here.

| Turbodoo file | Adapted from | Commit | Changes |
|---|---|---|---|
| `src/turbodoo/tui/compat.py` | `src/divide/app.py`, lines 14-35 (the Alt+letter fix) | `6e85a4ea1a4550a65630b1360732d496308c192d` | Moved into a function applied when the TUI starts (never at import) and made idempotent. |
| `src/turbodoo/tui/dialogs.py` | `src/divide/ui/dialogs.py` (`DialogScreen`, `_Dialog`, `MessageBox`) | `6e85a4ea1a4550a65630b1360732d496308c192d` | Uses textual-vision's `Frame`. No shadows, input histories or Divide colour roles. Sizing counts cell widths. Adds Turbodoo's About box. |
| `src/turbodoo/tui/dialogs.py` | `src/divide/ui/dialogs.py` (`FileList`, `FileDialog`, `SearchDialog`, `GotoLineDialog`, `shown_path`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | No input histories, list filter or passive scroll bar. textual-vision's `ListBox` colours. Find without Replace, origin or prompt. |
| `src/turbodoo/core/search.py` | `src/divide/editor/search.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Find only, without replace. No i18n in the core. Adds `find_wrapping`. |
| `src/turbodoo/tui/editor.py` | `src/divide/editor/div_editor.py` (`_render_line`, `reveal_cursor`), `src/divide/editor/theme.py` (`editor_theme`), `src/divide/ui/windows.py` (`EditorWindow`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Textual's own tree-sitter grammars instead of Divide's lexers. One fixed Borland theme. No diagnostics, completion, debugger or git marks. Saves through `turbodoo.services.files`. |
| `src/turbodoo/tui/explorer.py` | `src/divide/ui/windows.py` (`ProjectTree`: `FileEntry`, `MemberEntry`, members, fold and unfold) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Only Python files unfold, through `turbodoo.core.pysymbols`. No file operations, drag and drop, git marks, filter or folder watching. |
| `src/turbodoo/tui/outline.py` | `src/divide/ui/outline.py` (`OutlineTree`, `OutlineWindow`, the debounced redo) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Python symbols from `turbodoo.core.pysymbols`. No filter or palettes. The bar follows the cursor. A syntax error keeps the last good outline. |
| `tests/test_alt_keys.py` | `tests/test_alt_keys.py` | `6e85a4ea1a4550a65630b1360732d496308c192d` | The fix is applied explicitly. Adds tests for idempotence and for plain letters. |
| `tests/test_glyphs.py` | `tests/test_glyphs.py` and the CP437 set of `src/divide/glyphs.py` | `6e85a4ea1a4550a65630b1360732d496308c192d` | The CP437 set is kept in the test. Scans Turbodoo's own strings only. `screen_text` is not ported. |

## Dependencies (not copied)

- [Textual](https://github.com/Textualize/textual): MIT.
- [textual-vision](https://github.com/karellen/textual-vision) 0.0.1:
  Apache-2.0, pinned exactly.

No code from either is copied into Turbodoo.
