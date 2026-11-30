# Turbodoo architecture spike: what to learn and reuse from Divide

Status: **final revision for approval** (Issue
[#1](https://github.com/divengine/turbodoo/issues/1), PR
[#7](https://github.com/divengine/turbodoo/pull/7)). The technical direction
was accepted in the second architecture review. Nothing in this document is
implemented yet.

Revision history:

- **Second revision** (after the first review of PR #7):
  - It recorded the review's decisions (section 11).
  - It changed the capability model (7.3), the handling of Unicode (7.6),
    the credential rules (7.5), the package layout (7.2) and the licensing
    steps (6.2).
  - It split the prototype into the increments of issues #3, #5 and #6
    (section 9).
  - In the research on Divide (sections 2 to 4), only the Unicode lesson of
    4.1 was corrected, so that it applies to Turbodoo's own glyphs and not
    to Odoo data. The rest of sections 2 to 4, with their source references,
    was not changed.
- **Final revision** (after the second review of PR #7):
  - It records the seven final decisions (11.2). They concern SPDX headers,
    copyright and provenance (6.2), the licence declaration and Windows CI
    in #3 (9.1), the keyring as an optional extra and the order of credential
    sources (7.5), session-only capability reports (7.3), and the
    `instance info` command (9.3).
  - It makes two editorial corrections: this history, and the `httpx` row
    in section 8.
  - Sections 2 to 4 are not changed in this revision.

## 0. How to read this document

- **Verified** statements describe code that exists in Divide or in
  `textual-vision` and link to it. They were checked against Divide at
  commit [`6e85a4e`](https://github.com/divengine/divide/tree/6e85a4ea1a4550a65630b1360732d496308c192d)
  and `textual-vision` 0.0.1 (the version Divide pins).
- **Proposal** statements are recommendations for Turbodoo. They are marked
  *Proposal* or appear in sections 6 to 10.
- Statements about Odoo have one of two levels, and the document always
  says which (section 5):
  - **Documented**: stated in Odoo's current official documentation, read on
    the date of this revision. This is what Odoo says, not what a given
    installation does.
  - **Verified on an installation**: observed by a test against a real,
    named Odoo version and hosting type. **No Odoo statement in this document
    is at this level yet.** Turbodoo does not claim compatibility with a
    version until it is.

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
   input histories, the list filter, the glyph policy for Turbodoo's own
   decorative characters, and the Alt-key fix. Divide is GPL-3.0-or-later.
   Turbodoo first declares `GPL-3.0-or-later` in its own metadata, as part
   of #3 (6.2). Each ported file names its origin and the Divide commit it came
   from.
4. **No third package now, and no changes to Divide** (review decision).
   Small fixes may go upstream to textual-vision or Textual, but only when a
   problem is reproduced on its own with a test. A shared package may be
   considered in the future. It is not planned.
5. **Build Turbodoo around a UI-independent core and a capability model.**
   Turbodoo cannot assume source code, a shell, a database or even a running
   instance. Each data source is an adapter.
   - A capability is either *supported*, *unsupported*, *unknown* or *denied*,
     and it carries the evidence for that state.
   - What a target offers is kept apart from what the user is allowed to do
     on it.
   - Services refuse an operation when its state is anything but known and
     supported (they "fail closed").
   - The TUI, the CLI and, later, MCP all call the same service functions.
6. **Odoo 19 and 20 first.** The adapters are designed so that 18 can follow
   through the legacy RPC. Versions 17 and older are outside the initial
   scope. Python 3.11 is the minimum.
7. **The prototype is three separate increments, each its own PR:**
   - #3: the shell and the CLI;
   - #5: the local addon scan;
   - #6: read-only remote metadata, blocked until the target and capability
     contract of #4 is accepted.

   There is no single large prototype PR, and no command registry is built
   before a real case needs one.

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
  Divide's `screen_text` also changes external text (help books): it turns
  typography into ASCII and wide characters into `?`.
  *Lesson for Turbodoo (corrected in the second revision):*
  - Keep the ASCII/CP437 rule for Turbodoo's **own decorative glyphs**:
    frames, marks, bars and spinners.
  - Do **not** apply `screen_text` to Odoo data. Partner names, translations
    and field values keep their Unicode, and only their display is made safe
    (7.6).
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
| External API at all | A hosting plan or a server configuration that does not allow it |

### 5.1 Supported Odoo versions (review decision)

| Version | Status in Turbodoo | Meaning |
|---|---|---|
| 19, 20 | **Initial target** | Implemented and tested first. Supported only for what has been verified on an installation (5.3). |
| 18 | **Designed for, not supported** | The adapters must allow a legacy RPC path so that 18 can be added. Not tested, not advertised. |
| 17 and older | **Out of the initial scope** | Not designed for, not tested, not advertised. |

Turbodoo never shows or documents a version as supported before tests
against an installation of that version pass. Versions 19 and 20 are not
assumed to share every endpoint or permission.

### 5.2 Odoo API: documented behaviour

Read on 2026-11-28 in Odoo's official documentation. **Level: documented.**

| # | Statement | Source |
|---|---|---|
| D1 | The External JSON-2 API exists from Odoo 19 (`/json/2/<model>/<method>`), authenticated with an API key as a bearer token. | [External JSON-2 API (19.0)](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html) |
| D2 | The `X-Odoo-Database` header is optional. It is needed only when one server serves several databases for the same domain and the database cannot be chosen from the host name. | [External JSON-2 API (19.0)](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html) |
| D3 | The XML-RPC and JSON-RPC endpoints (`/xmlrpc`, `/xmlrpc/2`, `/jsonrpc`; the `common` and `object` services) are deprecated and scheduled for removal in Odoo 22 (fall 2028) and Online 21.1 (winter 2027). | [External RPC API (19.0)](https://www.odoo.com/documentation/19.0/developer/reference/external_rpc_api.html), [External RPC API (20.0)](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html) |
| D4 | The `db` service was removed in Odoo 20 (and Online 19.1). Listing or creating databases over RPC is not available there. | [External RPC API (20.0)](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html) |
| D5 | Other controllers declared `@route(type='jsonrpc')` (`type='json'` until 18) are not covered by the deprecation notice. | [External RPC API (20.0)](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html) |
| D6 | Each call runs with the access rights of the user who owns the API key, so access rules and record rules apply. | [External JSON-2 API (19.0)](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html) |

**Access to the external API depends on the hosting plan.** This was first
recorded here only as a community report
([forum](https://www.odoo.com/forum/help-1/does-odoo-have-a-rest-api-366585)).
*Corrected in #4:* the official 19.0 and 20.0 pages say it too: "Access to
data via the external API is only available on Custom Odoo pricing plans.
Access to the external API is not available on One App Free or Standard
plans." (fact D7 of [targets-and-capabilities.md](targets-and-capabilities.md#21-documented)).
Turbodoo must therefore treat "the external API is available" as *unknown*
until it has tried, and must never conclude from the version alone that the
API can be used.

### 5.3 Compatibility verified on installations

**Level: verified on an installation.** Empty at this revision.

| Behaviour | Odoo 19 | Odoo 20 | Hosting | Test | Date |
|---|---|---|---|---|---|
| *(none yet)* | | | | | |

This table is filled by the opt-in contract tests of #6 (10.2), never by
hand from documentation. Each row names the exact version (for example
`19.0` plus the server version the instance reports), the hosting type
(self-hosted, Odoo.sh, Online) and the test that observed it. Until a row
exists, the user interface and the documentation say "documented, not
verified" for that behaviour.

### 5.4 Consequences for the design

- The remote adapter discovers the protocol of each instance: JSON-2 when it
  answers, the legacy RPC only when it is allowed and needed (18 later). It
  records the protocol and the evidence for it (7.3).
- `X-Odoo-Database` is sent only when the connection profile names a
  database (7.5).
- The adapter maps failures to separate categories, so the user sees which
  one happened:
  - *authentication*: a bad or expired key;
  - *access denied*: the key is valid but the user lacks rights on this
    model;
  - *API unavailable*: no endpoint, or blocked by the plan or a proxy;
  - *unsupported operation*: this version or protocol has no such call;
  - *network*;
  - *unexpected answer*.

## 6. Reuse decision matrix (Proposal)

Options, as defined in the issue: **(a)** use textual-vision directly; **(b)**
port generic GPL code with attribution; **(c)** a small shared package used by
both; **(d)** a simpler Turbodoo-specific solution; **(e)** defer.

Option (c) was rejected for now by the review (6.1). The "Increment" column
says when a ported piece is first needed (section 9). A piece is not ported
before then.

| Subsystem (Divide source) | Decision | Increment | Coupling in Divide | Maintenance cost for Turbodoo | Notes |
|---|---|---|---|---|---|
| Application frame, menus, status line, windows, buttons, input lines, list boxes, `Command`/`CommandMessage` (textual-vision) | **(a)** | #3 | none (external package) | Low; pin `==0.0.1` and follow upstream | Upstream fixes only when the problem is reproduced on its own with a test. |
| Command dispatch (`run_command` with `match` over `CM_*` integers) | **(d)** | #3 | high: knows every feature | Low | Start with a plain mapping from the few TUI commands to handlers, using names, not integers. **No registry that also generates the CLI.** The TUI and the CLI share *services*, not command definitions. A shared table is reconsidered only if a real case appears, for example a command palette that must list CLI-equivalent operations. |
| Feature mixins on the app class | **(d)** | #3 | high | Medium | Keep the app thin. Features are controllers holding a reference to the app, so each one can be tested alone. Mixins were chosen in Divide to avoid indirection ([§10](https://github.com/divengine/divide/blob/6e85a4ea1a4550a65630b1360732d496308c192d/docs/software-architecture.md#10-quality-decisions)). With about 20 of them, the app's state is shared by every mixin. |
| Alt-key fix (app.py#L14-L35) | **(b)** | #3 | none | Medium: private API | Port it into `turbodoo.tui.compat`, with its test. Apply it when the TUI starts, not at import, so the CLI and the core never load it. |
| Drop shadows (ui/shadow.py) | **(e)**, then **(b)** | after #3 | low (one colour) | High: private compositor | The first version has no shadows. Port the code later, behind a switch, so a Textual upgrade can turn it off. |
| `DialogScreen`/`_Dialog`, `MessageBox` (ui/dialogs.py) | **(b)** partially | #3 | high (windows, history, search) | Low | Port the ~60 lines of the pattern (Enter presses the default button, histories saved on OK, shadows optional) into `turbodoo.tui.dialogs`. Do not port `FileDialog` or `SearchDialog`. |
| Progress box, `run_with_progress` (ui/progress.py) | **(b)** | #5 or #6 | medium (dialogs, themes) | Low | Port it when the first long job reaches the TUI. |
| Input histories (ui/history.py) | **(b)** later | after #6 | medium (config, windows) | Low | Useful for profile names. Not needed in the first increments. |
| List and tree filter (ui/filter.py) | **(b)** later | #5 or later | low | Low | Needed when there are long lists (models, fields, modules). |
| Frame scroll bars, `WheelList`, `RuleFrame` (ui/windows.py) | **(e)** | — | high (the same file as the Div editor) | — | Use textual-vision's defaults first. |
| Themes and palettes (themes.py) | **(a)** + **(d)** | #3 | medium | Low | Use textual-vision's `turbo-pascal`/`turbo-c` themes. Add our own roles only when needed. |
| Glyph policy (glyphs.py) | **(b)**, for Turbodoo's own glyphs only | #3 | none | Very low | Port the CP437 set and its test for Turbodoo's own decorative strings. **Do not port `screen_text` for external data.** Odoo data follows 7.6. |
| i18n with gettext (i18n.py) | **(d)** | #3 | low | Low | Write texts with `_()` from the start. Add catalogues later. |
| Config (config.py) | **(d)** | #3 (settings), #6 (profiles) | none | Very low | XDG JSON for settings and for connection profiles **without secrets** (7.5). |
| Credentials | **(d)**, new | #6 | — | Medium | Divide has none of its own (it relies on `gh` and `tea`). Environment injection, an explicitly selected keyring (optional extra `turbodoo[keyring]`), otherwise a non-echoing prompt (7.5). |
| Child processes (run/children.py) | **(b)** | when the first child process appears | none | Very low | Port it into `turbodoo.adapters.process`, not under the TUI. Add Windows Job Objects later, if needed. |
| Never-prompting subprocess execution (run/git.py#L76-L110) | **(b)** | same | low | Low | Extract the generic part into `turbodoo.adapters.process`: environment, new session, streaming lines, kill on cancel. |
| Git (run/git.py, ui/git.py) | **(e)** | — | ui/git.py high | High | Divide is the Git workbench. Turbodoo needs only branch and dirty state of an addons repository at first: a few `git` calls. |
| File watching (run/fswatch.py) | **(e)**, then **(b)** | — | none | Medium (platform differences) | Manual refresh first. Port it into `turbodoo.adapters` when a live addons tree is needed. |
| LSP client (lsp/) | **(e)** | — | medium | High | Turbodoo is not an editor first. Revisit when Python and XML editing is in scope. |
| Help engine (manual/) | **(e)** | — | medium | Medium | Use plain Markdown docs first. |
| Editor (editor/div_editor.py) | not reused | — | high (Div) | — | When an editor is needed, start from Textual's `TextArea` with its built-in Python and XML highlighting. |
| MCP server (mcpserver/) | **(e)** | — | medium (`protocol` imports `tools`) | — | Deferred, with the choice of transport and SDK. When it comes, first assess the official Python MCP SDK before maintaining our own protocol code. Keep Divide's design lesson: tools delegate to the same services. |
| Packaging (packaging/) | **(e)** | — | none | High | `pip`/`pipx`/`uv tool` first. The PyInstaller recipe is a good model when binaries are needed. |
| Test setup (conftest.py, fakes) | **(b)** | #3 | none | Very low | Configuration isolation, fake external programs, and a `wait_for` helper. |
| CI matrix (tests.yml) | **(b)** | #3 | none | Low | Linux, macOS and Windows from #3, with Python 3.11 and 3.12 where supported. Deterministic, bounded tests. No PHP. |
| Release manifest (VERSION + releases/) | **(b)** | #3 | none | Very low | The same rule and CI check. |

### 6.1 Shared package: not now (review decision)

There will be no third package now and no changes to Divide. A future
decision to create one is possible, but it is not scheduled and not tied to
a number of releases. The reasons from the first revision still apply:

1. Divide's candidate code cannot be separated without refactoring Divide.
2. A shared package would make one private-API break block both projects.
3. Turbodoo's needs are not known yet.

Instead, a fix that belongs upstream goes to textual-vision or Textual. It
does so only when the problem is reproduced on its own (outside Turbodoo
and Divide) and comes with a test. Candidates: Alt+letter arriving as a
character, and F10 not opening the first menu.

### 6.2 Licensing and attribution (review decision)

`LICENSE` holds the text of the GPL version 3. By itself, that text does not
say that Turbodoo's own files may be used under "version 3 **or any later
version**". Divide declares `GPL-3.0-or-later` in its `pyproject.toml`
(verified at `6e85a4e`).

**When (final decision 3).** The project metadata and the SPDX policy are put
in place as part of implementation issue **#3**, before any code is ported.
No separate PR is needed first, and this architecture PR stays
documentation-only. In #3, Turbodoo:

1. declares the licence in its metadata: `license = "GPL-3.0-or-later"` and
   `license-files = ["LICENSE"]` in `pyproject.toml` (PEP 639, as Divide
   does);
2. says the same in the README;
3. adds the SPDX headers described below.

**SPDX headers (final decision 1).**

- These files carry `SPDX-License-Identifier: GPL-3.0-or-later` in a comment:
  - every new first-party source file, tests included;
  - every ported source file.
- Formats that cannot carry a comment header (for example JSON fixtures,
  binary files and the `LICENSE` text itself) are not required to have one.

**Copyright and provenance (final decision 2).**

- Existing copyright and licence notices are **kept verbatim**.
- Divide's files have no named copyright holder. Verified at `6e85a4e`
  with `git grep`:
  - the README, `pyproject.toml` and the Python sources have no copyright
    line and no SPDX header;
  - the only matches are Babel's placeholder `Copyright (C) 2026
    ORGANIZATION` in the gettext catalogues.
- In that case Turbodoo **does not invent a holder** and does not write a
  line such as "Copyright the Divide authors" as a legal ownership notice. A
  commit author is not automatically the copyright holder.
- Instead, each ported file records its provenance next to the licence
  declaration, as in the header below.
- If the original file has its own copyright or licence notice, that notice
  is copied verbatim above the provenance line.

```python
# SPDX-License-Identifier: GPL-3.0-or-later
# Adapted from divengine/divide, src/divide/<path>, <full commit SHA>;
# changes: <what was changed>.
```

Rules:

- Record every ported file in a third-party provenance list
  (`docs/third-party.md`) with its source path, the full commit SHA and a
  summary of the changes. This list repeats the header; it does not replace
  it.
- Never copy code from textual-vision. It is Apache-2.0 and is used as a
  dependency. Apache-2.0 is compatible with GPLv3 for a combined work.

## 7. Proposed architecture

### 7.1 Layers and dependency rule

```mermaid
flowchart TB
    subgraph Interfaces["Interfaces (thin)"]
        TUI["turbodoo.tui<br/>Textual + textual-vision<br/>(tui.compat, tui.dialogs)"]
        CLI["turbodoo.cli<br/>argparse"]
        MCP["turbodoo.mcp<br/>(deferred)"]
    end
    subgraph App["Application services: turbodoo.services"]
        S["use-case functions<br/>scan_addons, describe_target, ...<br/>input: requests; output: results + problems"]
        Gate["require(): fail closed<br/>on capability and permission"]
    end
    subgraph Core["Domain core: turbodoo.core (pure, no I/O)"]
        M["Addon, Manifest, Version,<br/>Target, CapabilityReport, Problem"]
        R["rules: manifest parsing, dependency graph,<br/>version comparison"]
    end
    subgraph Ports["Ports: turbodoo.ports (Protocols)"]
        P["AddonSource, OdooClient,<br/>ProcessRunner, CredentialSource"]
    end
    subgraph Adapters["Adapters: turbodoo.adapters"]
        FS["fs_addons"]
        RPC["odoo_json2 (19, 20)<br/>odoo_legacy_rpc (18, later)"]
        Proc["process<br/>(children, never prompt)"]
        Cred["credentials<br/>(env, prompt, keyring)"]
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
   Process lifecycle code lives here (`turbodoo.adapters.process`), never in
   the TUI.
4. `tui`, `cli` and `mcp` build the adapters (a small composition root,
   `turbodoo.bootstrap`), call services, and display results. They contain no
   Odoo logic.
5. A result is plain data (dataclasses) that can be serialised to JSON, so
   the CLI's `--json` and, later, MCP return the same structure.

### 7.2 Package layout

The layout grows with the increments. Each directory appears in the increment
that first needs it (marked in brackets).

```
src/turbodoo/
  __init__.py            version from VERSION                          [#3]
  core/                  pure domain                                   [#3: one service; #5: addons; #6: targets]
  ports.py               typing.Protocol interfaces                    [#5]
  services/              one module per use-case group                 [#3]
  adapters/
    fs_addons.py         local addon source                            [#5]
    odoo_json2.py        JSON-2 client (19, 20)                        [#6]
    credentials.py       env / selected keyring (extra) / prompt       [#6]
    process.py           ported children + never-prompting runner      [when first needed]
  bootstrap.py           builds adapters; only place that knows concrete classes  [#3]
  config.py              XDG settings and profiles, never secrets      [#3, profiles in #6]
  cli/                   argparse entry point, --json                  [#3]
  tui/
    app.py               the shell                                     [#3]
    compat.py            ported Alt-key fix (terminal compatibility)   [#3]
    dialogs.py           ported dialog pattern                         [#3]
    progress.py          ported progress box                           [#5 or #6]
    windows/             feature windows                               [#5, #6]
tests/
  core/ services/ adapters/ cli/ tui/ test_layers.py conftest.py
```

There is no `turbodoo.tui.vision` catch-all subpackage. Ported code goes into
the module of its responsibility: terminal compatibility in `tui.compat`,
process lifecycle in `adapters.process`.

### 7.3 Capabilities, permissions and failing closed (sketch for #4)

The first revision proposed an `enum.Flag`. A flag can say only "has" or "has
not". It cannot express the four states the services need, and it cannot
say why. The second revision separates two questions:

1. **What does the target offer?** This depends on its version, protocol,
   hosting and configuration. Example: the JSON-2 API answers.
2. **May this user do this operation on this model or record now?** This
   depends on the API key's user, groups, access rules and record rules.

A positive answer to the first question never implies a positive answer to
the second. The final contract belongs to issue #4. This is the sketch it
should start from:

```python
class State(enum.Enum):
    SUPPORTED = "supported"      # the target offers it; evidence says how we know
    UNSUPPORTED = "unsupported"  # the target cannot do it (version, protocol, no source)
    UNKNOWN = "unknown"          # not probed yet, or the probe was inconclusive
    DENIED = "denied"            # offered, but this identity may not use it

@dataclass(frozen=True)
class Evidence:
    source: str        # "documented:D1", "probe:/json/2/... 200", "config", "error:403"
    detail: str        # human-readable reason, never a secret
    observed_at: datetime | None

@dataclass(frozen=True)
class Finding:
    capability: str    # "api.json2", "source.read", "metadata.models", "records.read"
    state: State
    evidence: tuple[Evidence, ...]

@dataclass(frozen=True)
class CapabilityReport:     # what the target offers; session-scoped, never persisted
    target: TargetIdentity  # URL, database (if any), server version as reported
    findings: Mapping[str, Finding]

@dataclass(frozen=True)
class PermissionCheck:      # asked per operation, never cached as a global truth
    operation: str          # "read", "search_read", "fields_get"
    model: str              # "ir.model", "res.partner"
    state: State            # SUPPORTED or DENIED or UNKNOWN
    evidence: tuple[Evidence, ...]
```

Rules for services:

- **Session-scoped (final decision 6).**
  - Capability reports and permission findings live only for the session.
    They are never stored with a named profile.
  - They are probed on connection, and probed again when authorization may
    have changed: after an access-denied or authentication error, a change of
    key or profile, or a refresh asked for by the user.
  - The final lifetime and invalidation rules belong to #4.
- **Fail closed.** `require(report, "metadata.models")` returns the finding
  when the state is `SUPPORTED`. For any other state it returns a `Problem`
  with that state and the evidence. `UNKNOWN` is not treated as `SUPPORTED`.
  The service may probe first, and if it cannot probe, it refuses.
- **Authorization is checked where it happens.** A `SUPPORTED`
  `metadata.models` does not mean that `ir.model` can be read. The adapter
  turns an access error from Odoo into `PermissionCheck(state=DENIED)` for
  that model and operation. It does not mark the whole capability as
  denied, because a different model may still be readable.
- **Evidence is kept apart by level.** A finding based only on documentation
  (for example "JSON-2 exists in 19") has `source="documented:..."`. The UI
  shows it as "expected, not yet confirmed on this instance" until a probe
  confirms it.
- **Read-only by default.** No capability in the first increments allows
  writing. When mutating operations are added (not before #4 is accepted),
  they need a visible plan and an explicit confirmation.

Examples (the final tables go to #4):

| Profile | `source.read` | `api.json2` | `metadata.models` | `records.write` |
|---|---|---|---|---|
| Local addons folder only | SUPPORTED (config) | UNSUPPORTED (no target) | UNSUPPORTED | UNSUPPORTED |
| Odoo 20 profile, not yet probed | UNSUPPORTED | UNKNOWN (documented:D1) | UNKNOWN | UNSUPPORTED (read-only scope) |
| Same profile after probing, limited user | UNSUPPORTED | SUPPORTED (probe) | SUPPORTED, but `ir.model` read DENIED (error:403) | UNSUPPORTED |

The TUI uses the same report: a menu item whose capability is not
`SUPPORTED` is disabled, and the status line shows the reason from the
evidence.

### 7.4 One operation, several interfaces

The interfaces share the *service function* and its *result type*. Each one
defines its own commands, arguments and key bindings.

```python
# services/addons.py
def scan_addons(source: AddonSource) -> ScanResult:
    """Every addon under the source: manifest, version, depends, problems."""

# cli: turbodoo addons scan ./addons --json
result = services.addons.scan_addons(FsAddonSource(path))
print(json.dumps(asdict(result), ensure_ascii=False))

# tui: Addons > Scan folder...
result = await asyncio.to_thread(scan_addons, source)
AddonsWindow(result).show()

# mcp (deferred): a tool that calls the same function and returns the same JSON
```

### 7.5 Credentials and connection profiles (review decision)

> **Revised by [targets-and-capabilities.md](targets-and-capabilities.md),
> sections 4 and 5** (review of PR #9). Profiles became *instances* with one
> or more *routes*. Each route chooses one credential provider (session, OS
> store, a future vault, an explicitly named environment variable, or the
> system tool), with no fallback chain and no global `TURBODOO_API_KEY`. The
> rules below on what never holds a secret still apply.

A **connection profile** is a named entry in the settings, for example
`[profiles.staging]`. It holds the URL, an optional database name (sent as
`X-Odoo-Database` only when set), the protocol, if one is forced, and a
reference to where the secret comes from. A profile **never contains the
secret**.

Where the secret comes from (final decision 5). The first source that
applies is used:

1. **Environment injection**: `TURBODOO_API_KEY`, or a per-profile variable
   named in the profile. This is for CI, containers and ephemeral sessions.
2. **An explicitly selected keyring.** The profile, or the user, selects the
   OS keyring for that profile. It is never used implicitly.
   - The support is the optional extra **`turbodoo[keyring]`**. It is added
     at the connection-adapter stage (#6) and is not a default dependency.
   - Only a secure backend is accepted. If the extra is not installed, or
     the backend is not secure (for example a plaintext or "fail" backend),
     Turbodoo reports an error for that profile.
   - There is **no plaintext fallback**.
3. **Otherwise, an interactive prompt that does not echo the key**
   (`getpass` in the CLI, a password input in the TUI). The key is kept in
   memory for the session only.
   - Turbodoo **never prompts in a non-interactive run**, for example when
     stdin is not a terminal, in CI or under `--json`. There, a missing
     secret is an authentication error that names the profile and the
     sources tried.

Rules:

- No required persistent storage of secrets.
- Never in the JSON settings file, a positional CLI argument or an option
  that takes the secret itself (`--api-key VALUE` is not offered).
- Never in logs, error messages, test recordings or tracked files.
- Errors name the profile, never the key. Redaction is tested (10.1).
- Recorded HTTP fixtures are synthetic. No real endpoint or data is
  committed (#6).

### 7.6 Text from Odoo and from other programs (review decision)

Two kinds of text are drawn on the screen, under different rules:

| Text | Rule |
|---|---|
| **Turbodoo's own decorative glyphs**: frames, marks, scroll bars, spinners | ASCII and CP437 only, enforced by a test (ported from Divide's glyphs test). |
| **Data**: Odoo values, manifest strings, file names, messages of external programs | **Preserved exactly** in the core, in results and in `--json` output (`ensure_ascii=False`, UTF-8). Never transliterated, replaced or dropped. |

Only the **display** of data is made safe, in the TUI and in the CLI's text
output:

- **Control characters and escape sequences** (C0, C1, `ESC`, and the
  bidirectional override characters U+202A to U+202E and U+2066 to U+2069)
  are shown as visible escapes, for example `\x1b`. They are never sent to
  the terminal. This stops an Odoo value from moving the cursor, changing
  the title or hiding text.
- **Width is measured in terminal cells**, with Rich's `cell_len`, which
  Textual uses. Truncation and padding happen on cell boundaries, never in
  the middle of a wide character or a combining sequence, and are marked
  with `...`.
- **Normalisation is not applied to stored or exported data.** Search and
  filters may compare NFC-normalised, case-folded copies. The original value
  is what is shown and returned.
- **A character the terminal cannot draw** stays in the data. The display
  may show it as the terminal does. Turbodoo does not replace it with `?` in
  results.

Test scenarios are in 10.1.

## 8. Alternatives and tradeoffs

| Decision | Alternative | Why the proposal |
|---|---|---|
| textual-vision directly | Plain Textual widgets | The Turbo Vision look and command model are the project's identity, and they are already built. The cost is a pre-1.0 dependency, which we pin. |
| textual-vision directly | Depend on `divide` for its widgets | Brings Div, tree-sitter and pygls along, and makes Divide a library, which the issue forbids. |
| Port selected code | Fork Divide and delete what is not needed | A fork keeps Divide's architecture (mixins, integer commands, Div-coupled windows). Removing that is more work than porting six small modules. |
| Per-interface commands over shared services | One registry that generates the menus, the palette and the CLI | A shared registry is an abstraction without a second real user yet (review decision). The services are the shared contract. Revisit when a real case needs it. |
| Controllers per feature | Mixins on the app | Testable alone, explicit dependencies. The cost is passing `app` around. |
| Ports and adapters | Services call `httpx`/`subprocess` directly | Turbodoo has several sources for the same question (files, API, later database). Ports make the "no source / no shell / no DB" cases testable with fakes. The cost is one Protocol per source. |
| Four-state capabilities with evidence, separate from permissions | `enum.Flag` | A flag cannot tell *unknown* from *unsupported* or *denied*, cannot give a reason, and suggests that a capability authorizes every model (7.3). |
| Preserve Unicode data, make only the display safe | Divide's `screen_text` on all external text | Odoo data is the user's data: changing it on screen or in exports is wrong. The real risks are control sequences and cell widths, and these are handled directly (7.6). |
| No shadows at first | Port the compositor patch at once | It is the riskiest private API, and it does not change what the tool does. |
| `httpx` for Odoo calls (Proposal, to be evaluated in #6) | `xmlrpc.client` from the standard library | JSON-2 is plain HTTP+JSON, and `httpx` supports timeouts and a mock transport for tests. The legacy RPC for 18 can use the standard library behind the same port. |
| Environment, explicitly selected keyring (optional extra), otherwise a non-echoing prompt | A required keyring, or keys in config.json | Headless and ephemeral machines often have no secure keyring backend. Keys in a plain file give access to production data. A keyring without a secure backend must not quietly become a plaintext store (review decisions). |
| MCP deferred, official SDK assessed first | Port Divide's standard-library MCP implementation | Maintaining a protocol implementation is ongoing work. The SDK is assessed when MCP is in scope (review decision). |

## 9. Implementation increments (Proposal)

The single prototype of the first revision is replaced by three increments.
Each one is its own PR, reviewed and merged separately, and none starts
before this study is accepted. They aim to be small, and no size is promised.

```mermaid
flowchart LR
    R1["#1 this study<br/>(accepted)"] --> I3["#3 shell + CLI<br/>+ one pure service"]
    I3 --> I5["#5 local addon scan"]
    R1 --> C4["#4 target and<br/>capability contract"]
    I3 --> I6["#6 read-only<br/>remote metadata"]
    C4 --> I6
```

### 9.1 Increment #3: shell, CLI and the layer boundaries

- **Scope:**
  - `pyproject.toml` (Python >= 3.11, `license = "GPL-3.0-or-later"`), with
    VERSION and `releases/`;
  - the SPDX and provenance policy of 6.2, in place before the first ported
    file (`docs/third-party.md` included);
  - `turbodoo --help` and `turbodoo --version` with stable exit codes;
  - one trivial pure service, for example `about()` returning the version
    and the platform, used by both the CLI and the TUI;
  - the textual-vision shell: menu bar, desktop, status line, one window,
    one dialog, Alt+X to quit;
  - `tui.compat` (the ported Alt fix) and `tui.dialogs` (the ported dialog
    pattern), with attribution;
  - the glyph test for Turbodoo's own strings;
  - the layer-import test;
  - CI on Linux, macOS and Windows from this increment, with Python 3.11 and
    3.12 where supported, and tests that are deterministic and bounded in
    time.
- **Not in it:** Odoo, credentials, profiles, addons, shadows, the progress
  box, process adapters, a command registry.
- **Acceptance:** as in #3. It installs in a clean virtual environment, the
  CLI and TUI open and close, and the tests pass on the matrix.

### 9.2 Increment #5: local addon scan, no server

- **Scope:**
  - `core.manifest`: parses `__manifest__.py` with `ast.parse` and
    `ast.literal_eval` only, and never executes it;
  - `core.addons`: the dependency graph, with missing dependencies and
    cycles reported as `Problem`s;
  - Odoo version strings, for example `19.0.1.2.0`;
  - `ports.AddonSource`, the `adapters.fs_addons` adapter and
    `services.addons.scan_addons`;
  - `turbodoo addons scan PATH [--json]`;
  - optionally a read-only Addons window.
- **Diagnostics instead of crashes:**
  - a malformed manifest;
  - a manifest that is not a literal;
  - folders without permission;
  - nested repositories;
  - folders that are not modules;
  - symbolic link loops.
- **Results separate structure from meaning:** "a manifest was found and
  read" is a different result from "this is a valid Odoo module".
- **Unicode:** manifest strings keep their Unicode in `--json` output, and
  the scenarios of 10.1 apply.
- **Not in it:** running Odoo, generation, full Python analysis, LSP, file
  watching.

### 9.3 Increment #6: read-only remote metadata (blocked by #4)

- **Starts when:** #4 has accepted the target, profile and capability
  contract that 7.3 sketches.
- **Scope:**
  - connection profiles and credentials (7.5);
  - an `adapters.odoo_json2` client for 19 and 20;
  - target identity (the server version as reported);
  - probing that fills the `CapabilityReport`;
  - reading metadata where the user is allowed: models, fields, modules,
    paginated, with bounded answers;
  - the error categories of 5.4;
  - `turbodoo instance info PROFILE [--json]` to inspect a running Odoo
    instance, and one listing command. `OdooTarget` may stay the broader
    internal abstraction (final decision 7, to be checked against #4).
- **Not in it:**
  - writing records, SQL, running code on the server, transfers;
  - the legacy RPC (18);
  - database management.
- **Acceptance:** fixture-based tests, and a documented procedure for
  contract tests against non-production 19 and 20 instances. Their results
  fill 5.3. Nothing is claimed for a version without a row there.

## 10. Test plan (Proposal)

### 10.1 Per increment

| Level | What | Tools | Increment |
|---|---|---|---|
| Architecture | the import rules of 7.1 (`core` imports nothing of the project or third parties, `services` imports no interface or adapter) | pytest + `ast` over `src/` | #3 |
| Glyphs | only ASCII/CP437 in Turbodoo's own decorative strings | ported test | #3 |
| Key parser | Alt+letter arrives without a character, as in Divide's test_alt_keys.py | pytest | #3 |
| CLI | `main(argv)` with captured output, exit codes, JSON compared with the service result | pytest | #3, #5, #6 |
| TUI | the shell starts, a menu opens with Alt+letter and F10, a dialog opens and closes with Enter and Esc, Alt+X quits | `App.run_test`, Pilot, a `wait_for` helper | #3 (about 5 tests) |
| Core unit | manifest parsing (valid, invalid, non-literal, hostile input that must not run), dependency graph, versions | pytest, synthetic fixtures in `tests/fixtures/addons/` | #5 |
| Unicode data | see the scenarios below | pytest; Pilot for the display | #5, #6 |
| Services | each service with fake ports (an in-memory source, a fake client with recorded answers) | pytest | #5, #6 |
| Capabilities | each of the four states, evidence kept, `UNKNOWN` refused, a model `DENIED` while the capability stays `SUPPORTED`, nothing persisted with the profile, a new probe after an access error | pytest | #6 |
| Adapter errors | authentication, access denied, API unavailable, unsupported, network and unexpected answer, each mapped to its category | `httpx.MockTransport`, synthetic answers | #6 |
| Secrets | the key never appears in logs, exceptions, `repr` of profiles, `--json` output or recordings; no CLI option takes it; the order of the sources (environment, selected keyring, prompt) is respected; no prompt in a non-interactive run; an insecure keyring backend is refused | pytest with a sentinel key and a search of the captured output; a fake keyring backend | #6 |

**Unicode scenarios** (values pass through the core, `--json` and the TUI
display):

| Scenario | Example | Expected |
|---|---|---|
| Accented Latin, precomposed | `Société Générale`, `Müller GmbH` | identical in results and JSON; shown as written |
| Combining characters | `e` + U+0301, Vietnamese `Nguyễn` written with combining marks | not normalised in results; width counted in cells; truncation never separates a mark from its base |
| CJK, wide characters | `株式会社テスト`, `北京有限公司` | identical in results; each character counted as two cells; a column with a fixed width is padded on cell boundaries |
| Emoji and ZWJ sequences | `Café ☕`, a family emoji | preserved; display width taken from Rich's `cell_len`, so it may differ between terminals, and the test does not depend on it |
| Right-to-left text | `شركة`, `חברה` | preserved; bidirectional override characters in data are shown as escapes |
| Control characters in data | a name holding `\x1b[2J` or `\x07` | preserved in JSON (escaped by the JSON encoder); shown as visible escapes in the TUI and in text output; never emitted raw |
| Non-UTF-8 manifest bytes (#5) | a manifest in Latin-1 | a diagnostic naming the file; no crash; no guessed decoding presented as fact |

### 10.2 Contract tests against real Odoo (opt-in, #6)

- They run only when `TURBODOO_TEST_PROFILE` points to a non-production
  instance. They are skipped otherwise, and never run on pull requests from
  forks.
- One run per version (19, 20) and hosting type available.
- The results become rows of 5.3, with the version the server reports.
- No endpoint, database name, key or record is committed.

### 10.3 Rules taken from Divide

- Configuration is isolated in every test (an `autouse` fixture with
  `XDG_CONFIG_HOME`).
- No fixed sleeps.
- Fake external programs instead of mocks of `subprocess`.
- Few UI tests, and most behaviour tested in the core.
- `encoding="utf-8"` is always explicit.
- CI runs on Linux, macOS and Windows from #3, with Python 3.11 and 3.12
  where supported. The matrix is widened only after the dependencies are
  tested on it.

## 11. Review decisions

### 11.1 Decisions from the first review of PR #7

| Topic | Decision | Where applied |
|---|---|---|
| Odoo versions | 19 and 20 first; adapters ready for 18 through the legacy RPC; 17 and older outside the initial scope; nothing advertised without tests | 5.1, 5.3, 9.3 |
| Python | Minimum 3.11; CI on 3.11 and 3.12, on Linux, macOS and Windows where appropriate (Windows from #3: 11.2) | 9.1, 10.3 |
| Shared package | None now; no changes to Divide; upstream fixes only when reproduced with tests; a future decision, not an obligation | 1, 6.1 |
| MCP | Deferred, including the transport and SDK choice; the official Python SDK is assessed first; tools delegate to services | 6, 8 |
| Credentials | Environment, a non-echoing prompt, optional keyring where it is secure; named profiles; optional database; no plaintext config, positional secrets, logs or committed keys (precedence and extra: 11.2) | 7.5 |
| Ported code | Focused modules: `turbodoo.tui.compat` for the terminal, `turbodoo.adapters.process` for processes; no `tui.vision`; GPL attribution with commit | 6, 7.2 |
| Capabilities | Four states with evidence; target capabilities apart from user permissions; fail closed | 7.3 |
| Unicode | ASCII/CP437 only for Turbodoo's own glyphs; Odoo data preserved; control sequences and cell widths handled; scenarios tested | 4.1, 7.6, 10.1 |
| Increments | #3, #5 and #6 as separate PRs; no command registry generating the CLI before a real case | 9, 6 |
| Odoo facts | Documented behaviour separated from behaviour verified on installations; plan restrictions; `X-Odoo-Database`; clear permission failures | 0, 5 |
| Licensing | Declare `GPL-3.0-or-later` in metadata and SPDX headers before porting | 6.2 |

### 11.2 Final decisions from the second review of PR #7

The seven questions left open by the second revision are resolved:

| # | Topic | Decision | Where applied |
|---|---|---|---|
| 1 | SPDX | `SPDX-License-Identifier: GPL-3.0-or-later` in every new first-party source file, tests included, and in every ported source file; not required in formats that cannot carry a header | 6.2 |
| 2 | Copyright attribution | Existing notices kept verbatim. For Divide files without a named holder, no holder is invented and no "Copyright the Divide authors" notice is written. Each file records `Adapted from divengine/divide, <path>, <full commit SHA>; changes: ...` next to the SPDX line, and the file is listed in the third-party provenance list. A commit author is not automatically the copyright holder | 6.2 |
| 3 | Licence declaration | `GPL-3.0-or-later` metadata and the SPDX policy are added in #3, before any code is ported. No separate PR first. This PR stays documentation-only | 6.2, 9.1 |
| 4 | CI | Windows from #3, with Linux and macOS, on Python 3.11 and 3.12 where supported. Tests deterministic and bounded | 6, 9.1, 10.3 |
| 5 | Keyring | Optional extra `turbodoo[keyring]` at the connection-adapter stage, not a default dependency. Secure backends only, with no plaintext fallback. Order: environment, an explicitly selected keyring, otherwise a non-echoing prompt. Never a prompt in a non-interactive run | 6, 7.5, 8, 10.1 |
| 6 | Capability reports | Session-scoped only, never persisted with a profile. Probed on connection and again when authorization may have changed. The final lifetime and invalidation rules belong to #4 | 7.3, 10.1 |
| 7 | CLI naming | `turbodoo instance info PROFILE` inspects a running Odoo instance. `OdooTarget` may stay a broader internal abstraction, to be checked for consistency in #4 | 9.3 |

### 11.3 Open items outside this study

None of these block this study. Each one has an owner issue:

- **#4:** the final target, profile and capability contract, including the
  lifetime and invalidation of capability reports, and whether
  `OdooTarget` and `instance` fit together.
- **#6:** the choice of HTTP client (`httpx` is to be evaluated there).
- **#6:** the first rows of the verified-compatibility table (5.3).
- **Later:** MCP (transport and SDK), and the legacy RPC adapter for Odoo 18.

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
[External RPC API (20.0)](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html)
(documented level, read on 2026-11-28).
Reported, not official: [hosting plan and external API (forum)](https://www.odoo.com/forum/help-1/does-odoo-have-a-rest-api-366585).
