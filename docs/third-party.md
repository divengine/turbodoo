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
| `src/turbodoo/tui/dialogs.py` | `src/divide/ui/dialogs.py` (`DialogScreen`, `_Dialog`, `MessageBox`, `FileList`, `shown_path`, `file_info`, `FileDialog`, `SearchDialog`, `replace_prompt`, `information`, `GotoLineDialog`, `browse_into`, `InputDialog`, `confirm`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's search options, filter, histories, shadows and colour roles. `MessageBox` is sized from cell widths. Adds Turbodoo's About box and its prompts for unsaved changes and for files changed on disk. |
| `src/turbodoo/tui/themes.py` | `src/divide/themes.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Token kinds are Textual's tree-sitter capture names instead of Div's, PHP's, JSON's, INI's and CSV's lexers. CSS variables are `$turbodoo-<role>`. Div-only tokens are left out. |
| `src/turbodoo/tui/colors.py` | `src/divide/ui/colors.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | An Odoo model as the sample, in Turbodoo's editor. The choice is kept in Turbodoo's user preferences. |
| `src/turbodoo/services/preferences.py` | `src/divide/config.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's own `preferences.json`. `%APPDATA%` on Windows without `XDG_CONFIG_HOME`. The write is atomic. |
| `src/turbodoo/tui/windows.py` | `src/divide/ui/windows.py` (`_overlay`, `RuleFrame`, `IndicatorFrame`, `Rule`, `VRule`, `HRule`, `WheelList`, `PassiveScrollBar`, `FrameScrollBar`, `_TVWindow`, `MessageItem`, `MessageList`, `LocationsWindow`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Only the generic window chrome and the list of locations. |
| `src/turbodoo/tui/filter.py` | `src/divide/ui/filter.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's i18n. |
| `src/turbodoo/tui/history.py` | `src/divide/ui/history.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Histories live in Turbodoo's user preferences. Uses `$turbodoo-` colour roles. |
| `src/turbodoo/tui/shadow.py` | `src/divide/ui/shadow.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's themes. |
| `src/turbodoo/tui/icons.py` | `src/divide/ui/icons.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Marks for an Odoo addon's files (Python, XML views, CSV access rights, PO translations, the manifest) instead of Div's and PHP's. |
| `src/turbodoo/tui/shell.py` | `src/divide/app.py` (`DropMenuBar`, `SPINNER`, `HintStatusLine`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | None beyond the module they live in. |
| `src/turbodoo/tui/app.py` | `src/divide/app.py` (parts: the theme and colour depth at start-up, `watch_theme`, the desktop CSS, `get_default_screen`, `compose`, `busy`, `_cycle`, `_free_number`, `action_window`, `_initial_query`, `search_dialog`, `search`, `_replace`, `_select_in`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's desktop, commands, safety prompts and atomic saves. The Python debugger of `tui/debug.py`. File > New Odoo module (`tui/scaffold.py`). No Div, PHP, web or MCP features. |
| `src/turbodoo/core/search.py` | `src/divide/editor/search.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Messages without Divide's i18n. Adds `find_wrapping`. |
| `src/turbodoo/tui/findfiles.py` | `src/divide/ui/findfiles.py`, `src/divide/ui/palette.py` (`project_files`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | A time budget besides the file and match bounds. `.pyc` files are skipped. |
| `src/turbodoo/tui/editor.py` | `src/divide/editor/div_editor.py` (`_render_line`, `reveal_cursor`, `apply_palette`, `set_server_diagnostics`, `diagnostic_at`), `src/divide/editor/theme.py` (`editor_theme`, `all_themes`), `src/divide/ui/windows.py` (`EditorWindow`; from `EditorView`: `set_change_marks`, `render_line`, `MARGIN_MARKS`, the completion, signature and documentation boxes, `_on_key`, `on_blur`, `on_click`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5`; the debugger's marks (`EditorView.set_debug_marks`, `render_line`) from `0505ed5a5cdcd2dcbaa035cfb711a845dad25e77` | Textual's own tree-sitter grammars instead of Divide's lexers. Completion from the language server only. Diagnostics drawn as highlights of TextArea's lines. Ctrl+click goes to the definition. A click on a line number toggles its breakpoint. Saves through `turbodoo.services.files`. Enter keeps the indentation. |
| `src/turbodoo/tui/explorer.py` | `src/divide/ui/windows.py` (`ProjectTree` with its git marks, `ProjectWindow`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Python files unfold into Odoo models, fields and methods (`turbodoo.core.pysymbols`). No folder watching. |
| `src/turbodoo/tui/explorer_ops.py` | `src/divide/ui/explorer.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's Explorer, editors and Outline. The open folder cannot be deleted. A delete warns about windows with unsaved changes first. |
| `src/turbodoo/tui/outline.py` | `src/divide/ui/outline.py` (`OutlineTree`, `OutlineWindow`, the debounced redo) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Python symbols from `turbodoo.core.pysymbols`. No filter. The bar follows the cursor. A syntax error keeps the last good outline. |
| `src/turbodoo/services/git.py` | `src/divide/run/git.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's names. Left out: discard, switch, branch listing, creation and deletion, fetch, pull, push, merge and abort, stashes, amend. This slice changes nothing but the index and new commits. `run` and `Result` now come from TurboFrame's `turboframe.process`. |
| `src/turbodoo/tui/git.py` | `src/divide/ui/git.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's windows, Explorer, editors, dialogs and layout. Left out: Blame, Branches, pull, push, fetch, discard, amend, merge, stash and new branches. The commit dialog has no amend option. |
| `src/turbodoo/tui/diffview.py` | `src/divide/ui/diffview.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Turbodoo's git service, themes and preferences. Syntax colours from Turbodoo's editor. |
| `src/turbodoo/core/lsp.py` | `src/divide/lsp/__init__.py` (`line_starts`, `to_position`, `to_offset`, `_bisect`, `from_snippet`, `plain_markup`), `src/divide/ui/lsp.py` (`clean_hover`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | No server table here. `clean_hover` keeps Python's code and drops Markdown's rules and escapes. |
| `src/turbodoo/services/lsp.py` | `src/divide/lsp/client.py` (`LspSession`, `ServerDiagnostic`, `Location`, `uri_of`, `diagnostics_in`, the temp directory), `src/divide/lsp/__init__.py` (`ServerSpec`, `find_command`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Python's servers (basedpyright, pyright) instead of PHP's. The settings come from the Python environment and the Odoo source roots (`PythonSetup`, `odoo_tree`). Adds references. |
| `src/turbodoo/tui/completion.py` | `src/divide/ui/completion.py` (`CompletionPopup`, `InfoPopup`, `signature_lines`), `src/divide/lang/div/complete.py` (`CARET`, `Completion`, `CompletionResult`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | The completion's data classes live here. |
| `src/turbodoo/tui/lsp.py` | `src/divide/ui/lsp.py` (`LspMixin`, `signature_layout`, `completion_result`, `ServersDialog`) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | One Python server for the open folder. `PythonSetupDialog` (the interpreter and the Odoo source roots) instead of the choice of a server. Adds Find references, the Problems window and Go back. The hover shows in a box under the cursor. |
| `src/turbodoo/services/debug.py` | `src/divide/run/dbgp.py` (`DebugError`, `Location`, `Frame`, `DebugSession`: its states, `start`, `stop`, `_shutdown`) | `0505ed5a5cdcd2dcbaa035cfb711a845dad25e77` | The Debug Adapter Protocol with debugpy's adapter instead of DBGp with Xdebug. Threads, scopes and expandable variables. Python and Odoo launch targets. The debugged process is ended by its process id. |
| `src/turbodoo/tui/debug.py` | `src/divide/ui/runner.py` (`PickList`, `DEBUG_CSS`, `_ListWindow`, `CallStackWindow`; from `RunMixin`: `_run_init`, `debugging`, `paused`, `_script_to_run`, `debug_start`, `sync_breakpoints`, `debug_resume`, `_debug_paused`, `_debug_ended`, `debug_reset`, `debug_hint`, `refresh_debug_marks`, `toggle_breakpoint`, `select_frame`, `refresh_debug_windows`) | `0505ed5a5cdcd2dcbaa035cfb711a845dad25e77` | Python through debugpy and DAP instead of PHP with Xdebug. The session's events update the IDE as they come. A Variables window of expandable scopes instead of Watches. The program's output in its own window. Odoo server targets are confirmed before they start. No web requests, Function tests or evaluate dialog. |
| `tests/test_alt_keys.py` | `tests/test_alt_keys.py` | `6e85a4ea1a4550a65630b1360732d496308c192d` | The fix is applied explicitly. Adds tests for idempotence and for plain letters. |
| `tests/test_glyphs.py` | `tests/test_glyphs.py` and the CP437 set of `src/divide/glyphs.py` | `6e85a4ea1a4550a65630b1360732d496308c192d` | The CP437 set is kept in the test. Scans Turbodoo's own strings only. `screen_text` is not ported. |
| `tests/test_ci_policy.py` | `tests/test_ci_policy.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's paths; `docs/` that the tests read is code; `TURBODOO_ACCEPTANCE_STRICT`. |
| `.github/scripts/ci_policy.py` | `.github/scripts/ci_policy.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's name; the `docs/` files the tests read (`READ_BY_TESTS`) are code. |
| `.github/workflows/tests.yml` | `.github/workflows/tests.yml (the changes, docs, acceptance, terminal, release-note and ci-ok jobs)` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's matrix (Python 3.11 and 3.12 on every system), its wheel check, no PHP or Node. |
| `.github/workflows/release.yml` | `.github/workflows/release.yml` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | turbodoo's binaries and packages, plus its wheel and sdist, and the terminal scenarios on the Linux binary; no MSIX, Store or winget jobs. |
| `acceptance/conftest.py` | `acceptance/conftest.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | `TURBODOO_` variables; the language server and debugger preconditions; five minutes per scenario. |
| `acceptance/requirements.txt` | `acceptance/requirements.txt` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's extras. |
| `acceptance/support/__init__.py` | `acceptance/support/__init__.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's support modules. |
| `acceptance/support/isolation.py` | `acceptance/support/isolation.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's settings folders; synthetic fixtures instead of the examples. |
| `acceptance/support/checkpoints.py` | `acceptance/support/checkpoints.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's name and variables. |
| `acceptance/support/pilot.py` | `acceptance/support/pilot.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's name. |
| `acceptance/support/processes.py` | `acceptance/support/processes.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's children (the language server, the debugger, git). |
| `acceptance/support/terminal.py` | `acceptance/support/terminal.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | The turbodoo command. |
| `acceptance/journeys/test_support_checks.py` | `acceptance/journeys/test_support_checks.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Without the generator's artifact checks; Turbodoo's app. |
| `packaging/turbodoo.spec` | `packaging/divide.spec` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's packages and grammars, pygls, and debugpy's sources (its adapter runs from the binary). |
| `packaging/turbodoo_main.py` | `packaging/divide_main.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | The binary also runs debugpy's adapter. |
| `packaging/nfpm.yaml` | `packaging/nfpm.yaml` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's package. |
| `packaging/turbodoo.wxs` | `packaging/divide.wxs` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's product and upgrade code. |
| `packaging/appimage/AppRun` | `packaging/appimage/AppRun` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's binary. |
| `packaging/manifests.py` | `packaging/manifests.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's names, description and tags. |
| `tools/install.sh` | `tools/install.sh` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | The turbodoo command, with the `[python]` extra. |
| `tools/wiki_shots.py` | `tools/wiki_shots.py` (`rasterise`, `save`, `settle`, `until`, `main`) | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's own shots, on synthetic demo addons made in a temporary folder. |
| `tools/screencast.py` | `tools/screencast.py` (`Recorder`, the captions, `write_srt`, `write_concat`, the GIF and MP4 filters, `main`) | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's own scenes; English only. |
| `docs/acceptance-testing.md` | `docs/acceptance-testing.md (the method and its sections)` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Rewritten for Turbodoo's scenarios and tools. |
| `releases/README.md` | `releases/README.md` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's files; no winget or Store sections; what the binaries carry. |

## Dependencies (not copied)

- [TurboFrame](https://github.com/divengine/turboframe), pinned to commit
  `3387f0cbb2e09358738744f681cb3c394c56efcf`: GPL-3.0-or-later. `turboframe.process` starts,
  tracks, runs and stops the processes Turbodoo starts (git, the language server, the debugger, the
  shell routes); it holds what `services/children.py` and git's runner held here.
- [Textual](https://github.com/Textualize/textual): MIT.
- [textual-vision](https://github.com/karellen/textual-vision) 0.0.1:
  Apache-2.0, pinned exactly.
- [pygls](https://github.com/openlawlibrary/pygls) and its
  [lsprotocol](https://github.com/microsoft/lsprotocol): Apache-2.0 and MIT.
- [basedpyright](https://github.com/DetachHead/basedpyright), optional
  (`turbodoo[python]`): MIT. It runs as a separate process; Turbodoo only
  speaks the Language Server Protocol to it.
- [debugpy](https://github.com/microsoft/debugpy), optional
  (`turbodoo[python]`): MIT. Its adapter runs as a separate process;
  Turbodoo only speaks the Debug Adapter Protocol to it.

No code from any of them is copied into Turbodoo.
