# Turbodoo architecture spike: what to learn and reuse from Divide

Status: **proposal for review** (Issue [#1](https://github.com/divengine/turbodoo/issues/1)).
Nothing in this document is implemented yet.

## 0. How to read this document

- **Verified** statements describe code that exists in Divide or in
  `textual-vision` and link to it. They were checked against Divide at
  commit [`6e85a4e`](https://github.com/divengine/divide/tree/6e85a4ea1a4550a65630b1360732d496308c192d)
  and `textual-vision` 0.0.1 (the version Divide pins).
- **Proposal** statements are recommendations for Turbodoo. They are marked
  *Proposal* or appear in sections 6 to 10.
- **Assumption** statements are about Odoo and must be confirmed by a test
  against a real instance before code depends on them.

Divide links below use the base
`https://github.com/divengine/divide/blob/6e85a4e…/` (shortened to `divide:`
in the link text). The full commit hash is in each URL.

## 1. Summary

1. **Use `textual-vision` directly as the widget toolkit.** It is a separate,
   Apache-2.0 package (Karellen, Inc.). Both Divide and Turbodoo can depend on
   it, and depending on it does not tie Turbodoo to Divide. Pin it exactly, as
   Divide does, because it is at version 0.0.1 with a single release.
2. **Do not reuse Divide's UI modules as a library.** Code that looks generic
   is not separate from Divide's Div features. `ui/windows.py`, the base of
   every window, imports `DivEditor` and Div completion, and `ui/dialogs.py`
   imports `ui/windows.py`. Turbodoo can only reuse them by porting selected
   pieces.
3. **Port a small set of generic pieces with attribution:** child-process
   cleanup, never-prompting subprocess execution, the progress box pattern,
   input histories, the list filter, the glyph policy and the Alt-key fix.
   Both projects are GPL-3.0-or-later, so this is allowed. Each ported file
   names its origin and the Divide commit it came from.
4. **Defer the shared package.** A third package (for example
   `divengine-tvkit`) is justified only when both projects need the same code
   and that code is stable. Today the candidate code depends on private
   Textual APIs (shadows, Alt keys) that change between Textual versions, so
   a shared package would spread that risk to two projects.
5. **Build Turbodoo around a UI-independent core and a capability model.**
   Turbodoo cannot assume source code, a shell, a database or even a running
   instance. Each data source is an adapter, and the application services ask
   for capabilities, not for a connection type. The same service functions
   serve the TUI, the CLI and, later, MCP.
6. **The first prototype is small:** a textual-vision shell with one window
   and one dialog, plus `turbodoo addons scan PATH` and `turbodoo instance
   info URL` from the same services, with pure-core tests and two pilot tests.

## 2. What Divide is, architecturally (verified)

Divide is an IDE for Divengine generators. It is a Textual application
composed from about 20 feature mixins on top of `textual_vision.app.Application`:
[divide:src/divide/app.py#L377](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L377).
Its documented layers
([software-architecture.md §4](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/software-architecture.md#4-logical-view))
are:

- presentation: `divide.app` and `divide.ui`;
- editor: `divide.editor`;
- languages: `divide.lang`, UI-independent;
- services: `divide.run`, `divide.mcpserver`, `divide.outline`, `divide.lsp`,
  `divide.manual`, `divide.themes`, `divide.config`.

Key mechanisms, verified in code:

| Mechanism | Where | Notes |
|---|---|---|
| Command dispatch | [app.py#L978](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L978) `action_command`, [app.py#L1018](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L1018) `run_command` | Bindings, menus, the status line and the palette all post `CommandMessage`. `run_command` is a `@work` worker with one large `match` over `CM_*` integers (`Command.USER + n`, about 90 constants, [app.py#L160-L246](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L160-L246)). |
| Key bindings | [app.py#L391-L437](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L391-L437) | Many bindings are `priority=True` so that `TextArea` does not consume them first. `action_command` ignores them while a dialog or progress screen is on top. |
| Alt+letter fix | [app.py#L14-L35](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L14-L35) | Changes the private tables `textual._ansi_sequences.ANSI_SEQUENCES_KEYS` and `textual._xterm_parser.XTermParser._sequence_to_key_events` when the module is imported. Tested by [tests/test_alt_keys.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/tests/test_alt_keys.py). |
| Drop shadows | [ui/shadow.py#L118-L173](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/shadow.py#L118-L173) | Subclasses the private `textual._compositor.Compositor`, overrides `_render_chops`, writes `_dirty_regions` and replaces `screen._compositor`. The geometry (`compute_shadow_spans`) is pure and tested without a terminal. |
| Modal dialogs | [ui/dialogs.py#L41-L101](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/dialogs.py#L41-L101) | `DialogScreen(ModalScreen)` with shadows. `_Dialog` adds the Turbo Vision rule that Enter presses the default button and remembers input histories when the dialog closes with OK. Callers use `await app.run_dialog(d)` inside a worker. |
| Progress box | [ui/progress.py#L174-L239](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/progress.py#L174-L239) | `run_with_progress(app, dialog, job, verdict)` runs a coroutine under a modal box. Esc cancels the task, the box shows a verdict and closes itself. |
| Child processes | [run/children.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/run/children.py) | `PR_SET_PDEATHSIG` on Linux, plus `track()` and `kill_all()` at exit. |
| Never-prompting git | [run/git.py#L76-L85](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/run/git.py#L76-L85) | `GIT_TERMINAL_PROMPT=0`, pagers off, `start_new_session` on POSIX so that ssh cannot ask for input on Divide's screen. |
| File notifications | [run/fswatch.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/run/fswatch.py), used at [ui/windows.py#L918-L974](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/windows.py#L918-L974) | watchdog, one watch per folder (never recursive), at most 64 folders, bursts merged over 0.3 s, a generation number to drop stale batches, `call_from_thread` back to the UI. |
| MCP server | [mcpserver/](https://github.com/divengine/divide/tree/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/mcpserver) | Standard library only. `tools.py` calls the same `divide.run` functions as the IDE. `protocol.py` handles both MCP eras. `http.py` and `stdio.py` are the transports. |
| Configuration | [config.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/config.py) | One JSON file under `$XDG_CONFIG_HOME`, read again on each access. |
| Packaging | [packaging/divide.spec](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/packaging/divide.spec) | PyInstaller with `collect_all` for `textual`, `textual_vision` and `divide`, plus explicit hidden imports for watchdog and the tree-sitter grammars. |
| CI | [.github/workflows/tests.yml](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/.github/workflows/tests.yml) | Linux (3.11, 3.12), macOS and Windows (3.12). The tests need real PHP, Composer and Xdebug. |

Size (verified with `wc -l`): about 55,500 lines of Python in `src/` and
`tests/`, 71 entries in `tests/`, and `app.py` alone is 2,765 lines.

## 3. Findings per subsystem (verified)

### 3.1 textual-vision

- It provides `Program`/`Application` (menu bar, desktop and status line),
  `Window`, `Frame`, `Dialog`, `MenuBar`/`MenuBox`, `StatusLine`, `Button`,
  `InputLine`, `ListBox`, `CheckBoxes`/`RadioButtons`, `ScrollBar`, the
  `Command` enum and `CommandMessage`. About 4,800 lines.
- Its key routing is in `Program.on_key`: pre-process views (the menu bar)
  first, then focus, then post-process views (the status line), then
  Alt+letter hotkeys across the screen's children.
- Its modal API is `Program.execute_dialog`, which wraps the dialog in a
  `ModalScreen`. Divide uses its own `DialogScreen` instead, to add shadows and
  Esc handling.
- It is at 0.0.1, with one tag and one later commit ("Bump version to 0.0.2.dev")
  in [karellen/textual-vision](https://github.com/karellen/textual-vision). The
  API may change without notice, so it must be pinned exactly.
- Divide fills gaps through private attributes of textual-vision too:
  `DropMenuBar` uses `_menu_box` and `_open_menu_box`
  ([app.py#L287-L311](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L287-L311)).

### 3.2 How the "generic" UI pieces depend on each other

This is the main finding for reuse. The modules that look generic depend on
each other, and they also depend on Div-specific modules:

```mermaid
flowchart LR
    dialogs["ui/dialogs.py"] --> windows["ui/windows.py"]
    dialogs --> history["ui/history.py"]
    dialogs --> filter["ui/filter.py"]
    dialogs --> shadow["ui/shadow.py"]
    dialogs --> search["editor/search.py"]
    history --> windows
    history --> config["config.py"]
    progress["ui/progress.py"] --> dialogs
    progress --> shadow
    progress --> themes["themes.py"]
    shadow --> themes
    windows --> diveditor["editor/div_editor.py (Div)"]
    windows --> complete["lang/div/complete.py (Div)"]
    windows --> outline["outline (Div, PHP...)"]
    windows --> completion["ui/completion.py"]
    gitui["ui/git.py"] --> dialogs & progress & windows & diffview["ui/diffview.py"]
    classDef div fill:#fdd,stroke:#a00
    class diveditor,complete,outline div
```

Sources:
[ui/windows.py#L36-L44](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/windows.py#L36-L44),
[ui/dialogs.py#L27-L31](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/dialogs.py#L27-L31),
[ui/history.py#L24-L27](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/history.py#L24-L27),
[ui/progress.py#L35-L37](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/progress.py#L35-L37),
[ui/git.py#L44-L51](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/git.py#L44-L51).

Consequences:

- Importing Divide's `MessageBox` loads the Div editor and Div completion. A
  dependency on `divide` would therefore bring Div, tree-sitter grammars and
  pygls into Turbodoo, and every Divide release would become a Turbodoo
  dependency update. **Turbodoo must not depend on `divide`**, as the issue
  requires.
- `ui/filter.py` (only Textual and i18n), `glyphs.py`, `config.py`,
  `run/children.py` and `run/fswatch.py` do not depend on Div. They are the
  only parts that can be lifted almost as they are.
- `ui/shadow.py` depends only on `themes.current()` for one colour, so the
  coupling is small. Its real cost is the private Textual API (see 3.3).

### 3.3 Private Textual APIs (verified)

| Use | Where | Risk |
|---|---|---|
| `textual._compositor.Compositor`, `_render_chops`, `_dirty_regions`, `screen._compositor` | ui/shadow.py | High. The compositor is Textual's core renderer and is not a public API. |
| `textual._ansi_sequences.ANSI_SEQUENCES_KEYS`, `XTermParser._sequence_to_key_events` (changed at import) | app.py#L14-L35 | Medium. The parser changes in Textual releases. The change is global for the process. |
| `textual._text_area_theme.TextAreaTheme` | [editor/theme.py#L6](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/editor/theme.py#L6) | Medium. Turbodoo does not need it at first. |
| `textual.widgets._directory_tree.DirEntry`, `textual.widgets._tree.TOGGLE_STYLE` | [ui/windows.py#L25-L26](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/windows.py#L25-L26) | Low to medium. |
| textual-vision `_menu_box`, `_open_menu_box` | app.py#L287-L311 | Medium. Upstream is pre-1.0. |

Divide controls this risk by pinning (`textual>=8.2,<9`,
`textual-vision==0.0.1`) and by tests that fail when a patch stops working
(test_alt_keys.py, test_shadow.py). Turbodoo should do the same, or avoid the
patch.

### 3.4 Services

- **`run/children.py`** (61 lines, standard library only): generic. Every
  external tool Turbodoo starts (git, `odoo-bin`, `psql`, ssh) needs it.
- **`run/git.py`** (901 lines): depends only on `children` and `i18n`. It is
  generic for git but large. Turbodoo needs `git status` and the current
  branch first, not the full Git UI.
- **`run/fswatch.py`** (227 lines): generic and carefully bounded. Its macOS
  FSEvents special case is a fix that cost real debugging (commit
  [e93fdb2](https://github.com/divengine/divide/commit/e93fdb2)).
- **`lsp/`**: generic over pygls, but for PHP servers. Turbodoo may later need
  Python (pylsp, pyright) and XML. That is a later decision.
- **`manual/`**: a Markdown help engine with SQLite FTS5 search, built for
  Divengine books. It is useful, but a TUI help system is not part of a first
  version.
- **`mcpserver/`**: `protocol.py` imports `tools.INSTRUCTIONS`, `Project` and
  `ToolError` ([protocol.py#L29-L31](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/mcpserver/protocol.py#L29-L31)),
  so it is not a separate library. The design is the useful part: tools that
  are thin wrappers over the same service functions, standard library only,
  paths confined, answers bounded, cancellation that kills child processes,
  loopback by default with Host and Origin checks.

### 3.5 Tests (verified)

- `pytest` with `asyncio_mode = "auto"`. UI tests drive the real app with
  `App.run_test()` and `Pilot`.
- [tests/conftest.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/tests/conftest.py)
  isolates `XDG_CONFIG_HOME` and `DIV_HOME` for every test, makes the progress
  box close at once, and fixes the language to English.
- External tools are faked with small programs (`fake_lsp_server.py`, and fake
  `gh`/`tea` that record their arguments) or skipped when they are missing.
- The [test plan](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/test-plan.md#4-environment-and-execution)
  says that UI tests can time out (`WaitForScreenTimeout`) under memory
  pressure, and that the suite should be run one file at a time on small
  machines.

## 4. Lessons from Divide's history (verified, from code and commits)

### 4.1 Terminal behaviour

- **Alt+letter.** Terminals send it as ESC plus the letter. Textual treated
  `ESC f` and `ESC b` as iTerm word moves, so Alt+F (File) never reached the
  menu. Every Alt+letter also arrived with its letter as a character, so input
  lines typed it. Fixed in commit
  [6aa5256](https://github.com/divengine/divide/commit/6aa5256).
  *Lesson:* test with a real terminal, not only Pilot. Pilot sends key names,
  not escape sequences.
- **Shortcuts the terminal keeps.** Windows Terminal keeps Ctrl+Shift+P and
  Ctrl+Shift+F, and many terminals send Ctrl+Shift+X as Ctrl+X. Divide uses
  Alt+P and Shift+F2 instead (commit
  [ef31bf3](https://github.com/divengine/divide/commit/ef31bf3),
  [software-architecture.md §7](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/software-architecture.md#7-deployment-view)).
  *Lesson:* no command should need Ctrl+Shift. Always offer an F-key or Alt
  alternative.
- **Widgets that take keys first.** `TextArea` binds Ctrl+W and F6, so app
  bindings need `priority=True`. Priority bindings then fire under dialogs,
  so `action_command` must check the current screen
  ([app.py#L978-L981](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py#L978-L981)).
  *Lesson:* decide in one place which screen owns the keyboard.
- **F10 and focus.** textual-vision highlights the menu bar on F10 but leaves
  the focus in the editor. Divide's `DropMenuBar` opens the first menu itself.
- **Nested dialogs.** Every modal is its own `ModalScreen`, pushed and awaited
  from a worker (`push_screen_wait`). Commit messages record race conditions
  when windows close while workers, timers or repaints still use them
  (commits [ecd743e](https://github.com/divengine/divide/commit/ecd743e),
  [ce1813b](https://github.com/divengine/divide/commit/ce1813b),
  [b0165bb](https://github.com/divengine/divide/commit/b0165bb)).
  *Lesson:* treat `frame`/`content` as optional while a window opens or
  closes ([ui/windows.py#L320-L333](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/windows.py#L316-L330)),
  and never touch widgets after an `await` without checking `is_mounted`.
- **Shadows.** Textual has no shadows. The only full solution found
  post-processes the compositor (private API). *Lesson:* this is the riskiest
  piece of the Turbo Vision look. Turbodoo should treat it as optional.
- **Resize.** A `Resize` can arrive before a window is laid out (commit
  [675baaa](https://github.com/divengine/divide/commit/675baaa)).
  *Lesson:* compute layout from the mounted size, and test resize by waiting
  for the expected state, not for a fixed time.
- **Glyphs.** Wide or missing characters shift lines and break frames.
  Divide allows only ASCII and CP437 in its own strings and enforces this with
  a test ([glyphs.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/glyphs.py)).
  Odoo data (partner names, translations) will contain any Unicode, so
  Turbodoo needs `screen_text`-style cleaning when it draws external text.
- **Colour depth.** Divide snaps colours to the 16 ANSI slots on 16-colour
  terminals and has monochrome themes.

### 4.2 Async work

- Commands run as Textual workers. Subprocesses use asyncio. CPU-bound
  searches use `asyncio.to_thread`. Debounce timers of 0.25 to 0.5 s delay
  slow checks.
- `run_with_progress` gives one rule for long jobs: a modal box, Esc cancels
  the asyncio task, and cancellation kills the child process.
- Without `children.py`, language servers and PHP processes stayed alive
  after the IDE closed. Turbodoo will start long-lived processes
  (`odoo-bin`, ssh tunnels), so this is required from the first day.
- External programs must never ask a question on the TUI's screen: no
  terminal prompts, pagers off, and a new session on POSIX.

### 4.3 File notifications

- Native notifications only, never polling; non-recursive watches with a limit
  (64), merged bursts with a 128-folder limit, and a generation number for
  stale batches. Editor buffers are never reloaded automatically.
- macOS FSEvents reports differently from inotify. Windows needed several
  fixes where Textual's `DirectoryTree` loader moved the cursor (commits
  [9541d2a](https://github.com/divengine/divide/commit/9541d2a),
  [a720c0b](https://github.com/divengine/divide/commit/a720c0b),
  [88e019a](https://github.com/divengine/divide/commit/88e019a)).
  *Lesson for Turbodoo:* an addons tree is useful, but a reliable tree that
  updates live is expensive. Use a manual refresh first and add watching later.

### 4.4 Test reliability

- Many fixes replaced fixed pauses with "wait until the state is reached"
  (commits [646103f](https://github.com/divengine/divide/commit/646103f),
  [9005dbb](https://github.com/divengine/divide/commit/9005dbb),
  [e7bc297](https://github.com/divengine/divide/commit/e7bc297),
  [7b710a1](https://github.com/divengine/divide/commit/7b710a1)).
  *Lesson:* start with a `wait_for(predicate, timeout)` helper in the test
  utilities and never use a bare `pause()` to wait for a result.
- Always isolate user configuration in tests (`XDG_CONFIG_HOME`).
- Each UI test starts a whole app and uses a lot of memory. Most behaviour
  should be tested in the pure core, and there should be few UI tests.

### 4.5 Cross-platform packaging

- Windows needed many path fixes: `/` in project-relative paths, UTF-8 file
  I/O everywhere, 8.3 short temp paths, `;` in ini values (commits
  [60c02be](https://github.com/divengine/divide/commit/60c02be),
  [34353a6](https://github.com/divengine/divide/commit/34353a6),
  [aa018e0](https://github.com/divengine/divide/commit/aa018e0)).
  *Lesson:* run CI on Windows from the first commit, with `encoding="utf-8"`
  always explicit.
- PyInstaller needs `collect_all` for Textual and textual-vision (CSS and lazy
  imports) and explicit hidden imports for watchdog's platform observers.
- Releases are driven by `VERSION` plus `releases/<version>.md`, checked in
  CI. Homebrew, Scoop, MSI, deb/rpm/apk and AppImage were each added over
  time, and winget and MSIX were later switched off for lack of credentials
  (commits [0b69530](https://github.com/divengine/divide/commit/0b69530),
  [bdf7bf4](https://github.com/divengine/divide/commit/bdf7bf4)).
  *Lesson:* start with `pipx`/`uv tool install` and add binaries when users
  ask for them.

## 5. Turbodoo constraints that differ from Divide

These come from Issue #1. Divide always has local files and local PHP.
Turbodoo cannot assume any of the following:

| Capability | Example situation where it is missing |
|---|---|
| Source code of addons | Inspecting a customer's Odoo.sh or SaaS instance |
| Shell on the server | Odoo Online, managed hosting |
| Database connection | Remote instance with only HTTP access |
| A running Odoo | Reviewing an addons repository before installing it |
| Admin rights | A user with an API key and limited groups |

Odoo API facts that matter for the design (**Assumption**, from the official
documentation, to confirm against real instances):

- Odoo 19 introduced the External JSON-2 API (`/json/2/...`, authenticated
  with API keys) as the replacement for the old RPC endpoints
  ([Odoo 19 External JSON-2 API](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html)).
- The XML-RPC and JSON-RPC endpoints (`/xmlrpc`, `/xmlrpc/2`, `/jsonrpc`) are
  deprecated and scheduled for removal in Odoo 22 and Online 21.1
  ([Odoo 19 External RPC API](https://www.odoo.com/documentation/19.0/developer/reference/external_rpc_api.html)).
- The `db` service was removed in Odoo 20 and Online 19.1
  ([Odoo 20 External RPC API](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html)).
  So database listing and creation over RPC must not be a core assumption.

**Consequence (Proposal):** the remote adapter needs a protocol choice per
instance (JSON-2 when available, legacy RPC when needed), discovered and
recorded at connection time, and each operation must fail with a clear
"not available on this instance" result, not with a crash.

## 6. Reuse decision matrix (Proposal)

Options, as defined in the issue: **(a)** use textual-vision directly; **(b)**
port generic GPL code with attribution; **(c)** a small shared package used by
both; **(d)** a simpler Turbodoo-specific solution; **(e)** defer.

| Subsystem (Divide source) | Decision | Coupling in Divide | Maintenance cost for Turbodoo | Notes |
|---|---|---|---|---|
| Application frame, menus, status line, windows, buttons, input lines, list boxes, `Command`/`CommandMessage` (textual-vision) | **(a)** | none (external package) | Low; pin `==0.0.1` and follow upstream | Report gaps upstream instead of patching them in two projects. |
| Command dispatch (`run_command` with `match` over `CM_*` integers) | **(d)** | high: knows every feature | Low | Use a command registry with names: `Command("addons.scan", handler, key, menu path)`. Menus, keys, the palette and the CLI can be generated from it. It replaces about 90 integer constants and one long `match` with one table. This is not a plugin framework: the table is static and in one module. |
| Feature mixins on the app class | **(d)** | high | Medium | Keep the app thin. Features are controllers holding a reference to the app, so each one can be tested alone. Mixins were chosen in Divide to avoid indirection ([§10](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/software-architecture.md#10-quality-decisions)). With about 20 of them, the app's state is shared by every mixin. |
| Alt-key fix (app.py#L14-L35) | **(b)** | none | Medium: private API | Port it into one module, `turbodoo/tui/compat.py`, with its test. Turbodoo must not change the parser at import, only when the app starts. Propose the fix to Textual upstream. |
| Drop shadows (ui/shadow.py) | **(e)**, then **(b)** | low (one colour) | High: private compositor | The first version has no shadows. Port the code when the shell is stable, behind a switch, so a Textual upgrade can turn it off. |
| `DialogScreen`/`_Dialog`, `MessageBox` (ui/dialogs.py) | **(b)** partially | high (windows, history, search) | Low | Port the ~60 lines of the pattern (Enter presses the default button, histories saved on OK, shadows optional). Do not port `FileDialog` or `SearchDialog`. |
| Progress box, `run_with_progress` (ui/progress.py) | **(b)** | medium (dialogs, themes) | Low | This is the main pattern for long Odoo operations (module install, data export). |
| Input histories (ui/history.py) | **(b)** later | medium (config, windows) | Low | Useful for URLs and database names. Not required in the prototype. |
| List and tree filter (ui/filter.py) | **(b)** later | low | Low | Needed when there are long lists (models, fields, modules). |
| Frame scroll bars, `WheelList`, `RuleFrame` (ui/windows.py) | **(e)** | high (the same file as the Div editor) | — | Use textual-vision's defaults first. |
| Themes and palettes (themes.py) | **(a)** + **(d)** | medium | Low | Use textual-vision's `turbo-pascal`/`turbo-c` themes. Add our own roles only when needed. |
| Glyph policy (glyphs.py) | **(b)** | none | Very low | Port it from the first commit, together with its test. Odoo data makes this more important, not less. |
| i18n with gettext (i18n.py) | **(d)** | low | Low | Write texts with `_()` from the start. Add catalogues later. |
| Config (config.py) | **(d)** | none | Very low | Same idea (XDG JSON). Turbodoo also needs **secrets** (API keys): use the system keyring, never the JSON file. |
| Child processes (run/children.py) | **(b)** | none | Very low | Port it as is. Add Windows Job Objects later, if needed. |
| Never-prompting subprocess execution (run/git.py#L76-L110) | **(b)** | low | Low | Extract the generic part into `adapters/proc.py`: environment, new session, streaming lines, kill on cancel. |
| Git (run/git.py, ui/git.py) | **(e)** | ui/git.py high | High | Divide is the Git workbench. Turbodoo needs only branch and dirty state of an addons repository at first: a few `git` calls. |
| File watching (run/fswatch.py) | **(e)**, then **(b)** | none | Medium (platform differences) | Manual refresh first. Port it when a live addons tree is needed. |
| LSP client (lsp/) | **(e)** | medium | High | Turbodoo is not an editor first. Revisit when Python and XML editing is in scope. |
| Help engine (manual/) | **(e)** | medium | Medium | Use plain Markdown docs first. |
| Editor (editor/div_editor.py) | not reused | high (Div) | — | When an editor is needed, start from Textual's `TextArea` with its built-in Python and XML highlighting. |
| MCP server (mcpserver/) | **(e)**, then **(d)** with the same design | medium (`protocol` imports `tools`) | Medium | Copy the design (thin tools over services, confined, bounded, cancellable). Decide later between Divide's standard-library approach and the official MCP SDK. |
| Packaging (packaging/) | **(e)** | none | High | `pip`/`pipx`/`uv tool` first. The PyInstaller recipe is a good model when binaries are needed. |
| Test setup (conftest.py, fakes) | **(b)** | none | Very low | Configuration isolation, fake external programs, and a `wait_for` helper. |
| CI matrix (tests.yml) | **(b)** | none | Low | Linux, macOS and Windows from the start. No PHP. |
| Release manifest (VERSION + releases/) | **(b)** | none | Very low | The same rule and CI check. |

### 6.1 Why not a shared package now (option c)

A shared package such as `divengine-tvkit` (shadows, Alt fix, dialog pattern,
progress box, filter, history, glyphs, children) would avoid two copies.
Arguments against creating it now:

1. **The code is not separable yet.** Moving it out requires refactoring
   Divide (`ui/windows.py` is tied to the Div editor). Issue #1 forbids
   changing Divide.
2. **It concentrates the private-API risk.** A Textual upgrade that breaks the
   compositor patch would block both applications at once. Two copies can
   upgrade at different times.
3. **Turbodoo's needs are not known yet.** A package extracted before the
   second user exists usually takes the shape of the first user.

**Proposal:** port the pieces with a header naming the origin, and keep
them in one subpackage (`turbodoo/tui/vision/`). After about two Turbodoo
releases, compare the copies with Divide. If they are still close and stable,
propose the shared package to both projects. A better alternative is to send
the generic fixes (Alt keys, F10 opening a menu, shadows) to `textual-vision`
upstream, which both projects already depend on.

### 6.2 Attribution rule for ported code (Proposal)

Every ported file starts with:

```python
# Ported from Divide (https://github.com/divengine/divide), src/divide/<path>,
# commit <hash>. Copyright the Divide authors. GPL-3.0-or-later.
# Changes: <what was changed>.
```

Both projects are GPL-3.0-or-later (Divide: [pyproject.toml](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/pyproject.toml);
Turbodoo: `LICENSE`). textual-vision is Apache-2.0 and is a dependency,
not copied code. Apache-2.0 is compatible with GPLv3.

## 7. Proposed architecture

### 7.1 Layers and dependency rule

```mermaid
flowchart TB
    subgraph Interfaces["Interfaces (thin)"]
        TUI["turbodoo.tui<br/>Textual + textual-vision"]
        CLI["turbodoo.cli<br/>argparse"]
        MCP["turbodoo.mcp<br/>(later)"]
    end
    subgraph App["Application services: turbodoo.services"]
        S["use-case functions<br/>scan_addons, describe_instance, ...<br/>input: requests; output: results + problems"]
        Cap["capability check<br/>(what a target can do)"]
    end
    subgraph Core["Domain core: turbodoo.core (pure, no I/O)"]
        M["Addon, Manifest, Version,<br/>Instance, Capability, Problem"]
        R["rules: manifest parsing, dependency graph,<br/>version comparison"]
    end
    subgraph Ports["Ports: turbodoo.ports (Protocols)"]
        P["AddonSource, InstanceClient,<br/>ProcessRunner, SecretStore, Clock"]
    end
    subgraph Adapters["Adapters: turbodoo.adapters"]
        FS["filesystem addons"]
        RPC["Odoo JSON-2 / legacy RPC (httpx)"]
        Proc["subprocess (children, never prompt)"]
        Key["keyring"]
    end
    TUI --> S
    CLI --> S
    MCP --> S
    S --> Core
    S --> P
    Adapters -.implements.-> P
    Adapters --> Core
```

Rules (enforced by a test that inspects imports, Proposal):

1. `core` imports only the standard library. No Textual, no HTTP, no
   filesystem access. It receives text and returns data.
2. `services` imports `core` and `ports`. It never imports `tui`, `cli`,
   `mcp` or a concrete adapter.
3. `adapters` implement `ports` and may import third-party libraries.
4. `tui`, `cli` and `mcp` build the adapters (a small composition root,
   `turbodoo.bootstrap`), call services, and display results. They contain no
   Odoo logic.
5. A result is plain data (dataclasses) that can be serialised to JSON, so
   the CLI's `--json` and MCP return the same structure.

### 7.2 Package layout

```
src/turbodoo/
  __init__.py          version from VERSION
  core/                pure domain: addons, manifest, versions, capabilities, problems
  ports.py             typing.Protocol interfaces
  services/            one module per use case group: addons.py, instance.py
  adapters/            fs_addons.py, odoo_rpc.py, proc.py (+ children), secrets.py
  bootstrap.py         builds adapters from config; the only place that knows concrete classes
  cli/                 __main__.py, commands (argparse subcommands, --json)
  tui/                 app.py (shell), commands.py (registry), windows/, dialogs/,
    vision/            pieces ported from Divide (compat, progress, dialog pattern, glyphs)
  config.py            XDG settings (no secrets)
tests/
  core/  services/  adapters/  tui/  test_layers.py  conftest.py
```

### 7.3 Capabilities instead of connection types (Proposal)

Every target (a local folder, a remote instance, later a database) declares
what it can do:

```python
class Capability(enum.Flag):
    READ_SOURCE = enum.auto()      # addon files can be read
    READ_METADATA = enum.auto()    # ir.module.module and similar, through the API
    READ_RECORDS = enum.auto()
    WRITE_RECORDS = enum.auto()
    SHELL = enum.auto()
    DATABASE = enum.auto()
```

Services check what they need and return `Problem("needs READ_SOURCE")`
when a capability is missing. The TUI disables menu items that need a
missing capability, using the same check. This is the main Turbodoo-specific
design decision. It is not a plugin system: capabilities are a fixed enum.

### 7.4 One operation, three interfaces

```python
# services/addons.py
def scan_addons(source: AddonSource) -> ScanResult:
    """Every addon under the source: manifest, version, depends, problems."""

# cli: turbodoo addons scan ./addons --json
result = services.addons.scan_addons(FsAddonSource(path))
print(json.dumps(asdict(result)))

# tui: Addons > Scan folder...
result = await run_with_progress(app, box, asyncio.to_thread(scan_addons, source), verdict)
AddonsWindow(result).show()

# mcp (later): tool "scan_addons" with {"path": ...}, the same function, the same JSON
```

The CLI is not a later addition. It is how the services are first tested by
a person, and it is useful in CI pipelines.

## 8. Alternatives and tradeoffs

| Decision | Alternative | Why the proposal |
|---|---|---|
| textual-vision directly | Plain Textual widgets | The Turbo Vision look and command model are the project's identity, and they are already built. The cost is a pre-1.0 dependency, which we pin. |
| textual-vision directly | Depend on `divide` for its widgets | Brings Div, tree-sitter and pygls along, and makes Divide a library, which the issue forbids. |
| Port selected code | Fork Divide and delete what is not needed | A fork keeps Divide's architecture (mixins, integer commands, Div-coupled windows). Removing that is more work than porting six small modules. |
| Command registry with names | Divide's integer `CM_*` plus `match` | Names make the CLI, the palette and the menus come from one table, and can be read in logs and tests. The cost is a small amount of indirection. |
| Controllers per feature | Mixins on the app | Testable alone, explicit dependencies. The cost is passing `app` around. |
| Ports and adapters | Services call `httpx`/`subprocess` directly | Turbodoo has several sources for the same question (files, API, later database). Ports make the "no source / no shell / no DB" cases testable with fakes. The cost is one Protocol per source. |
| Capability flags | Separate tools for "local" and "remote" modes | Users mix both (local addons compared with a remote instance). Flags allow one UI that shows only what works. |
| No shadows at first | Port the compositor patch at once | It is the riskiest private API, and it does not change what the tool does. |
| `httpx` for Odoo calls (Proposal) | `xmlrpc.client` from the standard library | JSON-2 is plain HTTP+JSON, and `httpx` supports async and timeouts. Legacy XML-RPC can use the standard library behind the same port if it is needed. |
| Keyring for API keys | Keys in config.json | Keys give access to production data and must not sit in a plain file. The cost is the dependency and a fallback for headless machines (environment variable). |

## 9. Smallest technical prototype (Proposal)

The goal is to prove two things: the Turbo Vision shell works with
textual-vision in Turbodoo's own structure, and the core is used through
services by both the CLI and the TUI.

**Scope**

1. `core`: `Manifest` parsing of `__manifest__.py` with `ast.literal_eval`
   (never `exec`), `Addon`, the dependency graph with missing dependencies and
   cycles reported as `Problem`s, and Odoo version strings such as `19.0.1.2.0`.
2. `services.addons.scan_addons(source)` and
   `services.instance.describe(client)` (server version, protocol, the user's
   identity; nothing that writes).
3. Adapters: `FsAddonSource` and `OdooClient` (JSON-2 first; the legacy path
   only if a test instance requires it).
4. CLI: `turbodoo addons scan PATH [--json]` and
   `turbodoo instance info URL [--json]`, with the API key from the keyring
   or `TURBODOO_API_KEY`.
5. TUI: the shell (menu bar, desktop, status line), the command registry,
   an Addons window (a list of addons with their problems), the Connect dialog,
   the ported progress box, and Alt+X to quit.
6. Ported: `children`, `glyphs.screen_text`, the Alt-key compatibility
   module, the dialog pattern and the progress box, each with its attribution
   header.

**Out of scope for the prototype:** shadows, file watching, git, editors,
LSP, help, MCP, database access, ssh, writes to any instance, packaging
beyond `pip install`.

**Estimated size:** about 1,500 to 2,500 lines including tests (an estimate,
not measured).

## 10. Test plan (Proposal)

| Level | What | Tools | Target share |
|---|---|---|---|
| Core unit | manifest parsing (valid, invalid, dangerous input), dependency graph, versions, capabilities | pytest, fixture addons in `tests/fixtures/addons/` | most tests |
| Services | each service with fake ports (in-memory source, fake client returning recorded answers) | pytest | many |
| Adapters | filesystem on `tmp_path`; Odoo client against recorded HTTP answers (`httpx.MockTransport`) | pytest | some |
| Contract (optional, opt-in) | the Odoo client against real Odoo 19 and 20 instances (Docker), skipped without `TURBODOO_TEST_ODOO_URL` | pytest, marker `odoo` | few, run nightly or by hand |
| CLI | `main(argv)` with captured output, JSON compared with the service result | pytest | few |
| TUI | the shell starts, a menu opens with Alt+letter and F10, the Connect dialog validates, a scan shows results, Esc cancels a slow fake job | `App.run_test`, Pilot, a `wait_for` helper | few (about 10) |
| Architecture | the import rules of 7.1 (`core` imports nothing of the project or third parties, `services` imports no interface) | pytest + `ast` over `src/` | 1 |
| Glyphs | only ASCII/CP437 in Turbodoo's own strings | ported test | 1 |
| Key parser | Alt+letter arrives without a character, as in Divide's test_alt_keys.py | pytest | 1 |

Rules taken from Divide: configuration isolated in every test (`autouse`
fixture), no fixed sleeps, fake external programs instead of mocks of
`subprocess`, and CI on Linux, macOS and Windows from the first pull
request.

## 11. Open questions for the reviewers

1. **Minimum Odoo versions.** Only 19 and 20, or 17 and 18 too? Older
   versions need the legacy RPC adapter from the start.
2. **Python version.** Divide requires 3.11. Should Turbodoo require 3.12 to
   simplify typing, or stay with 3.11 for older Ubuntu LTS hosts?
3. **Shared package.** Agree to revisit option (c) after two releases, or
   propose the generic fixes to `textual-vision` upstream now?
4. **MCP.** When MCP arrives, reuse Divide's standard-library approach or
   use the official SDK?
5. **Secrets.** Is a keyring dependency acceptable, with
   `TURBODOO_API_KEY` as the fallback on headless servers?
6. **Name of the ported subpackage**, `turbodoo.tui.vision`, and the
   attribution header of 6.2.

## 12. Sources

Divide, commit `6e85a4e`:

- [docs/software-architecture.md](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/software-architecture.md),
  [docs/design-model.md](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/design-model.md),
  [docs/test-plan.md](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/test-plan.md),
  [pyproject.toml](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/pyproject.toml)
- [src/divide/app.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/app.py),
  [ui/windows.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/windows.py),
  [ui/dialogs.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/dialogs.py),
  [ui/filter.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/filter.py),
  [ui/progress.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/progress.py),
  [ui/shadow.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/shadow.py),
  [ui/history.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/history.py),
  [ui/git.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/ui/git.py)
- [run/fswatch.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/run/fswatch.py),
  [run/children.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/run/children.py),
  [run/git.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/run/git.py),
  [lsp/](https://github.com/divengine/divide/tree/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/lsp),
  [manual/](https://github.com/divengine/divide/tree/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/manual),
  [mcpserver/](https://github.com/divengine/divide/tree/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/mcpserver),
  [config.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/config.py),
  [glyphs.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/src/divide/glyphs.py)
- [tests/conftest.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/tests/conftest.py),
  [tests/test_alt_keys.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/tests/test_alt_keys.py),
  [tests/test_shadow.py](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/tests/test_shadow.py),
  [.github/workflows/tests.yml](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/.github/workflows/tests.yml),
  [packaging/divide.spec](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/packaging/divide.spec)

textual-vision 0.0.1: [karellen/textual-vision](https://github.com/karellen/textual-vision)
(`app.py`, `dialogs.py`, `events.py`, `constants.py`, `menus.py`).

Odoo:
[External JSON-2 API (19.0)](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html),
[External RPC API (19.0)](https://www.odoo.com/documentation/19.0/developer/reference/external_rpc_api.html),
[External RPC API (20.0)](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html).
