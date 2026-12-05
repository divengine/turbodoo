# Acceptance and end-to-end testing

How Turbodoo's user journeys are tested from the outside, in CI, on every change: what the tests do,
where they live, how to run them and where their evidence goes. The scenarios themselves are in the
[acceptance catalogue](acceptance-catalogue.md). The method, the support code and the CI jobs are
adapted from [divengine/divide](https://github.com/divengine/divide) (`acceptance/`, its
`docs/acceptance-testing.md` and `.github/workflows/tests.yml`), as the file headers say.

## 1. Purpose

The unit and integration tests (`tests/`) check Turbodoo's parts. The acceptance tests check what a
developer does with the whole program: open a folder, edit and save, create an Odoo module, complete
Python names, debug a script, exit without leaving a process behind. They are automated, so nobody has
to repeat them by hand before a merge or a release, and each run keeps the screens it saw.

## 2. Two layers

- **J, user journeys** (`acceptance/journeys`): Turbodoo in the test's own process, driven by Textual's
  Pilot. A journey only presses keys and reads the screen (as text) or the disk. It never calls
  Turbodoo's methods to get somewhere, and checks nothing of its internal state.
- **T, the real terminal** (`acceptance/terminal`): the installed `turbodoo` command started in a
  pseudo-terminal by [tui-test](https://pypi.org/project/tui-test/) (Microsoft, MIT), which keeps a
  terminal emulator on the other side. The test sends the bytes a terminal sends and reads the screen a
  terminal shows, then checks the exit code and that every process the program started has ended.

- **W, the browser** (`acceptance/web`): `turbodoo --web 127.0.0.1:PORT` started as a user would, by the
  installed launcher or the packaged binary, and opened in Chromium through
  [Playwright](https://playwright.dev/python/) (Microsoft, Apache-2.0) with the address it printed. The test
  presses keys and clicks in the page, reads the screen from the page's terminal, and checks the files, the
  sessions (each tab is Turbodoo started again by the server) and that none is left after Ctrl+C.

A scenario that needs both is **J+T**: the journey keeps the detailed checks, and the terminal variant is
a smoke test of the same path.

## 3. Repository organization

| Path | What it holds |
|---|---|
| `acceptance/conftest.py` | TurboFrame's pytest plugin (`turboframe.testing.terminal`, prefix `TURBODOO` in `pyproject.toml`) gives the fixtures `box` (isolation), `evidence`, `checkpoint`, `no_process_left` and `terminal`, and the process check; Turbodoo adds the preconditions `language_server` and `debugpy` and the five-minute limit. |
| `acceptance/support/isolation.py` | `copy_fixture`: the synthetic addons a test opens, in its sandbox. |
| `acceptance/support/pilot.py` | `screen()` (TurboFrame's), `until()`, `until_on_screen()`: the screen as text, and waits on conditions. |
| `acceptance/support/terminal.py` | `turbodoo_command()`: what the terminal tests start (TurboFrame's `start`, `alt` and `exit_code` drive it). |
| `acceptance/journeys/test_at_*.py` | One file per journey, named after its ID. |
| `acceptance/terminal/test_rt_*.py` | One file per real-terminal scenario. |
| `acceptance/web/test_web_turbodoo.py` | The browser scenarios WEB-001 to WEB-003 (adapted from divide's). |
| `acceptance/journeys/test_support_checks.py` | The support's own checks: each must fail when what it guards is broken. |
| `acceptance/requirements.txt` | The tools besides `.[dev,python]`: `turboframe[terminal]` at Turbodoo's pin (tui-test and psutil), and Playwright for `acceptance/web`. |

`acceptance/` is not in the unit tests' `testpaths`: it runs only when it is named, so nothing runs twice.
Each test file's docstring repeats its scenario: the ID, the preconditions, the actions and what is expected.

## 4. Running them

```sh
pip install -e ".[dev,python]" -r acceptance/requirements.txt
python -m pytest -v acceptance/journeys    # the user journeys
python -m pytest -v acceptance/terminal    # the real terminal (Linux)
python -m playwright install chromium      # once, for the browser scenarios
python -m pytest -v acceptance/web         # Turbodoo in a browser (Linux and Windows)
```

`TURBODOO_ACCEPTANCE_STRICT=1` makes a scenario whose precondition is missing (basedpyright, debugpy,
tui-test) fail instead of being skipped: CI sets it, so a missing tool never passes as a skipped test.
`TURBODOO_ACCEPTANCE_COMMAND` names the binary the terminal and web tests start (a packaged binary, for a
smoke test before a release); by default it is the installed `turbodoo` launcher: in this Python's scripts
folder (`Scripts\turbodoo.exe` on Windows), else next to the interpreter.

## 5. Fixtures and isolation

- Each scenario works on a folder of its own, made by the test before Turbodoo starts, the way a
  developer's addons are already on disk. Fixtures are synthetic: no real customer code or data.
- The user's preferences, histories and global settings are replaced by an empty folder of the test
  (`XDG_CONFIG_HOME`, and `APPDATA` on Windows), and so are the caches (`XDG_CACHE_HOME`, `LOCALAPPDATA`).
- `TURBODOO_ACCEPTANCE_RUN` marks every process the test starts and every process those start (children
  inherit the environment): the language server, debugpy and the debugged program, git. After the
  scenario, `no_process_left` fails the test if any of them is alive, writes what is known of each to
  `processes.txt`, and kills them.
- No scenario touches a database or a network service other than the ones it starts itself.

## 6. Synchronization, timeouts and diagnostics

- No fixed sleeps. A journey waits for a condition (`until`, `until_on_screen`) with a deadline; a
  terminal test waits with tui-test's locators (`get_by_text(...).expect()`).
- A wait that fails says what it waited for and prints the screen.
- Every scenario has five minutes (`acceptance/conftest.py`), and the CI jobs dump the threads of a
  scenario still running after five minutes (`-o faulthandler_timeout=300`).
- A key that depends on the dialog having focus is sent only after something on the screen shows the
  dialog is there; a field whose content matters is emptied explicitly.

## 7. Evidence

- **Checkpoints**, kept whether the scenario passes or fails: the screen as SVG and as text at a moment the
  scenario has just confirmed, with `checkpoints.json` (order, name, caption). They go to
  `$TURBODOO_ACCEPTANCE_CHECKPOINTS/<test>/`.
- **Failure evidence**, kept only when the scenario fails (in its body or in a fixture's teardown): the
  screen, the terminal's trace, the processes left, and the checkpoints taken so far. It goes to
  `$TURBODOO_ACCEPTANCE_ARTIFACTS/<test>/`.

CI uploads both as the run's artifacts (`acceptance-checkpoints`, `terminal-checkpoints`, and on a failure
`acceptance-evidence`, `terminal-evidence`). A set of evidence worth keeping (the first run of `main`
after a release's merge, for instance) is published to
[divengine/qa-evidence](https://github.com/divengine/qa-evidence) under `projects/turbodoo/`, following
that repository's policy: the files exactly as the run produced them, with a manifest naming the run.
`python3 tools/qa_evidence.py RUN_ID --qa ../qa-evidence` cuts such a set from a run (the two jobs' pytest
sessions from their public logs, the checkpoint artifacts, each case's title and result, the manifest),
indexes it in the project's page and runs qa-evidence's validator; it commits and pushes nothing.

## 8. CI integration

`.github/workflows/tests.yml` has, besides the unit and integration matrix (Linux and Windows,
Python 3.11 and 3.12):

- `acceptance`: `acceptance/journeys` on ubuntu-latest, Python 3.12;
- `terminal`: `acceptance/terminal` on ubuntu-latest, Python 3.12;
- `web`: `acceptance/web` on ubuntu-latest and windows-latest, Python 3.12, with the launcher `pip install`
  made (on Windows `turbodoo.exe`, which starts Python as its child);
- `binary`: the one-file executable built from `packaging/turbodoo.spec`, then `acceptance/web` with
  `TURBODOO_ACCEPTANCE_COMMAND` naming it, on both systems;
- `ci-ok`: the one check to require. `.github/scripts/ci_policy.py gate` passes only when every job that
  applies passed. A pull request that changes only documentation (`docs/`, except what the tests read)
  may skip the test jobs, and nothing else.

`tests/test_ci_policy.py` checks the policy and the workflow's invariants: weakening the gate makes it fail.

## 9. Packaged-binary smoke tests

The terminal scenarios can run against a release binary instead of the installed package:
`TURBODOO_ACCEPTANCE_COMMAND=dist/turbodoo python -m pytest acceptance/terminal`. The release workflow
checks each binary with `--version`, and runs the terminal scenarios on the Linux x86_64 binary before it
is packaged: the debugger, whose adapter runs from inside the binary, included.

## 10. What the scenarios found

- Exiting while the language server was still starting left basedpyright running: the start finished
  after the exit and nothing stopped it (AT-001). Fixed: a start that ends after the stop is stopped too.
- `turbodoo --python PY FILE` was a usage error: the TUI's options worked only after the word `tui`
  (RT-002). Fixed: the options without a command are the TUI's.
