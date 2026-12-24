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
| `src/turbodoo/tui/colors.py` | `src/divide/ui/colors.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | An Odoo model as the sample, in Turbodoo's editor. The choice is kept in Turbodoo's user preferences. |
| `src/turbodoo/tui/icons.py` | `src/divide/ui/icons.py` | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Marks for an Odoo addon's files (Python, XML views, CSV access rights, PO translations, the manifest) instead of Div's and PHP's. |
| `src/turbodoo/tui/outline.py` | `src/divide/ui/outline.py` (`OutlineTree`, `OutlineWindow`, the debounced redo) | `ecad7e0b70df57a09eba89454430cb8191ffa5a5` | Python symbols from `turbodoo.core.pysymbols`. No filter. The bar follows the cursor. A syntax error keeps the last good outline. |
| `src/turbodoo/services/debug.py` | `src/divide/run/dbgp.py` (`DebugError`, `Location`, `Frame`, `DebugSession`: its states, `start`, `stop`, `_shutdown`) | `0505ed5a5cdcd2dcbaa035cfb711a845dad25e77` | The Debug Adapter Protocol with debugpy's adapter instead of DBGp with Xdebug. Threads, scopes and expandable variables. Python and Odoo launch targets. The debugged process is ended by its process id. |
| `src/turbodoo/tui/debug.py` | `src/divide/ui/runner.py` (from `RunMixin`: `_run_init`, `debugging`, `paused`, `_script_to_run`, `debug_start`, `sync_breakpoints`, `debug_resume`, `_debug_paused`, `_debug_ended`, `debug_reset`, `debug_hint`, `refresh_debug_marks`, `toggle_breakpoint`, `select_frame`, `refresh_debug_windows`) | `0505ed5a5cdcd2dcbaa035cfb711a845dad25e77` | Python through debugpy and DAP instead of PHP with Xdebug. The session's events update the IDE as they come. A Variables window of expandable scopes instead of Watches. The program's output in its own window. Odoo server targets are confirmed before they start. No web requests, Function tests or evaluate dialog. |
| `tests/test_alt_keys.py` | `tests/test_alt_keys.py` | `6e85a4ea1a4550a65630b1360732d496308c192d` | The fix is applied explicitly. Adds tests for idempotence and for plain letters. |
| `tests/test_ci_policy.py` | `tests/test_ci_policy.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's paths; `docs/` that the tests read is code; `TURBODOO_ACCEPTANCE_STRICT`; the binary job also runs RT-004 and checks the license texts. |
| `.github/scripts/ci_policy.py` | `.github/scripts/ci_policy.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's name; the `docs/` files the tests read (`READ_BY_TESTS`) are code. |
| `.github/workflows/tests.yml` | `.github/workflows/tests.yml (the changes, docs, acceptance, terminal, release-note and ci-ok jobs)` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's matrix (Python 3.11 and 3.12 on every system), its wheel check, no PHP or Node. |
| `.github/workflows/release.yml` | `.github/workflows/release.yml` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | turbodoo's binaries and packages, plus its wheel and sdist, and the terminal scenarios on the Linux binary; no MSIX, Store or winget jobs. |
| `acceptance/conftest.py` | `acceptance/conftest.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | `TURBODOO_` variables; the language server and debugger preconditions; five minutes per scenario. |
| `acceptance/requirements.txt` | `acceptance/requirements.txt` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's extras. |
| `acceptance/support/__init__.py` | `acceptance/support/__init__.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's support modules. |
| `acceptance/support/isolation.py` | `acceptance/support/isolation.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Synthetic fixtures instead of the examples; the sandbox is TurboFrame's. |
| `acceptance/support/pilot.py` | `acceptance/support/pilot.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's name. |
| `acceptance/support/terminal.py` | `acceptance/support/terminal.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c`, then `123da62ca5acc7ed99c7e9e0fd650757afb4fd0c` | The turbodoo command; the launcher looked for in the scripts folder first. |
| `acceptance/web/test_web_turbodoo.py` | `acceptance/web/test_web_divide.py` | `123da62ca5acc7ed99c7e9e0fd650757afb4fd0c` | Turbodoo's command and screens; CRLF kept by a save in the browser; Python completion and its language server (WEB-003). |
| `acceptance/journeys/test_support_checks.py` | `acceptance/journeys/test_support_checks.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Without the generator's artifact checks; Turbodoo's app. |
| `packaging/turbodoo.spec` | `packaging/divide.spec` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's packages and grammars, pygls, and debugpy's sources (its adapter runs from the binary). |
| `packaging/turbodoo_main.py` | `packaging/divide_main.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | The binary also runs debugpy's adapter. |
| `packaging/nfpm.yaml` | `packaging/nfpm.yaml` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's package. |
| `packaging/turbodoo.wxs` | `packaging/divide.wxs` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's product and upgrade code. |
| `packaging/appimage/AppRun` | `packaging/appimage/AppRun` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's binary. |
| `packaging/manifests.py` | `packaging/manifests.py` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's names, description and tags. |
| `tools/install.sh` | `tools/install.sh` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | The turbodoo command, with the `[python]` extra. |
| `tools/wiki_shots.py` | `tools/wiki_shots.py` (`rasterise`, `save`, `settle`, `until`, `main`) | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's own shots, on synthetic demo addons made in a temporary folder, with Odoo reached through links or a copy and a throwaway PostgreSQL for the debugger; every picture checked for private paths and names. |
| `tools/screencast.py` | `tools/screencast.py` (`Recorder`, the captions, `write_srt`, `write_concat`, the GIF and MP4 filters, `main`) | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's own scenes; English only; every frame checked as the shots are. |
| `docs/acceptance-testing.md` | `docs/acceptance-testing.md (the method and its sections)` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Rewritten for Turbodoo's scenarios and tools. |
| `releases/README.md` | `releases/README.md` | `dd1d00891f1e98bab93c8aa1c8ac1f696000568c` | Turbodoo's files; no winget or Store sections; what the binaries carry. |

## Turbops

[divengine/turbops](https://github.com/divengine/turbops), GPL-3.0-or-later.

| Turbodoo file | Adapted from | Commit | Changes |
|---|---|---|---|
| `packaging/licenses.py` | `packaging/licenses.py` | `999d6a4c7ce1a2480cf8ae3e99d0a0c4ac01225b` | `turbodoo` as the root; debugpy, which the binary carries; Turbodoo's README. |
| `packaging/license-texts/*.txt` | `packaging/license-texts/*.txt` | `999d6a4c7ce1a2480cf8ae3e99d0a0c4ac01225b` | None: the standard texts of the SPDX License List 3.27.0. |

## Dependencies (not copied)

- [TurboFrame](https://github.com/divengine/turboframe) v0.7.0, pinned to its tag's commit
  `1757c0159c6849edb04da1849cc9de8596f2e881`, with its `lsp` extra (pygls, the range Turbodoo already had),
  its `web` extra (aiohttp, Apache-2.0) and its `console` extra (pyavt, Apache-2.0, with compiled Rust parts; on
  Windows also pywinpty, MIT): GPL-3.0-or-later. Its `watch` extra is not installed: the Explorer does not watch
  folders. Nor is `hosted`: Turbodoo does not offer the hosted web mode.
  - The console: `turboframe.ui.console` (`ConsoleMixin`, `ConsoleWindow`, `local_session`) runs Run > Odoo shell
    (`tui/odoo_shell.py`): `odoo-bin shell` on a real terminal, never a system shell, so TurboFrame's New
    console is not offered (docs/architecture/console.md). The notices of pyavt's and pywinpty's Rust parts,
    which a frozen binary must ship, are listed in TurboFrame's `docs/third-party.md`, "The console in a frozen
    binary". The binaries carry them: `packaging/licenses.py` reads every package inside and the parts its SBOM
    lists, and stops the build when a license has no text; `turbodoo about --licenses` shows them, and the
    archives have them in `licenses/`.
  - The process lifecycle: `turboframe.process` starts, tracks, runs (`communicate`: the shell routes) and stops
    the processes Turbodoo starts (git, the language server, the debugger, the shell routes), with
    `quiet_env` (no prompts or pagers), `command_line` (the debugger's shown command line) and
    `split_arguments(strict=True)` (Run > Program and arguments and Odoo server: quotes keep spaces, on Windows
    too, and bad quoting is shown, not guessed).
  - The desktop: `turboframe.ui.app.DesktopApp` is the base of `TurbodooApp` (Textual's scroll bars kept:
    `CELL_SCROLLBARS = False`); `turboframe.ui` gives the Alt+letter fix, type to filter, the window chrome, the
    drop-down menu bar, the status line's hints, shadows, the palettes and colours (`tui/themes.py` keeps the
    `$turbodoo-` prefix), Options > Colors (`tui/colors.py`: Turbodoo's sample), the Explorer's file marks
    (`tui/icons.py`: an Odoo addon's file types), the input histories (`tui/history.py`: Turbodoo's
    preferences) and the dialogs (`tui/dialogs.py`: Turbodoo's About box).
  - The editor and its flows: `turboframe.ui.editor` (`tui/editor.py` says Turbodoo's languages and adds QWeb
    and SCSS), `turboframe.ui.editing` (open, save, save as, close, go to line: `tui/app.py`'s hooks),
    `turboframe.ui.searching` (Find, Replace, Search again), `turboframe.ui.findfiles` (`tui/findfiles.py`:
    Odoo's masks, the results along the bottom), `turboframe.ui.completion` and `turboframe.files` (reading and
    atomic saving), `turboframe.config.JsonStore` (`services/preferences.py`, the same file).
  - The Explorer: `turboframe.ui.explorer` (`tui/explorer.py`: Python files unfold into Odoo models, fields and
    methods, addons are marked; `tui/explorer_ops.py`: Add model, Add fields, Add controller and Add OWL
    component in its local menu).
  - Git: `turboframe.git` and `turboframe.ui.git` (`tui/git.py`: `GIT_FEATURES = frozenset()`, so only reading,
    staging, unstaging and new commits are offered), the diff viewer `turboframe.ui.diffview` (Turbodoo's
    preferences and editor colours).
  - The language server: `turboframe.lsp` (positions, snippets, hovers), `turboframe.lsp.session`
    (`services/lsp.py`: Turbodoo's session, its Python setup and Odoo source tree, basedpyright found in the
    developer's environment, the Odoo idioms left out) and `turboframe.ui.lsp` (`tui/lsp.py`: Options > Python
    and Odoo, Odoo's references before the server's). Since v0.3.0 (divengine/turboframe#69) a completion
    superseded by the next key is cancelled in the server, and an explicit one (Ctrl+Space, Edit > Complete)
    that gets no answer is asked once more, then says "<server> did not answer in time: no completion" instead
    of showing nothing (`COMPLETION_TIMEOUT` and `COMPLETION_RETRY`, 10 s each, Turbodoo keeps the defaults).
  - The web mode: `turboframe.web` (`cli/main.py`: `turbodoo --web [HOST:]PORT [--res COLSxROWS|auto]` reads
    Turbodoo's own options, then hands the interface to `web.launch`; each browser tab is `turbodoo tui ...`
    started again, with no terminal of its own). Its page carries xterm.js (MIT).
  - The debugger's list windows: `turboframe.ui.debugwindows` (`tui/debug.py` keeps the DAP session's IDE side).
  - Tests: `turboframe.text` (the glyph policy), `turboframe.testing` (`wait_for`, `dialog_ready`, isolated
    settings) and `turboframe.testing.terminal` (the acceptance fixtures, sandbox, process check and
    checkpoints; `turboframe[terminal]` installs tui-test and psutil).
- [Textual](https://github.com/Textualize/textual): MIT.
- [tzdata](https://github.com/python/tzdata), on Windows only: Apache-2.0. The IANA time zone database for
  Python's `zoneinfo`, which OQL's `today()` uses for the API user's time zone (Linux has the system's).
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
