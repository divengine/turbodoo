# The Odoo shell console

Status: **proposal for review, second version**, for 0.3.0. Nothing here is built. It uses TurboFrame's console
([docs/console.md](https://github.com/divengine/turboframe/blob/v0.5.3/docs/console.md)), which Turbodoo carries in
its dependency since 0.2.0 but does not install (the `console` extra) or offer.

## 1. Purpose

Turbodoo is for productivity with Odoo, in development and in administration: administering Odoo, its data and its
modules, not the server it runs on, which other tools do. Its console is therefore an **Odoo shell** (`odoo-bin shell`, Odoo's Python with `env`) on an instance, in a window with a real terminal. It is
never a system shell: no `bash`, no `cmd.exe`, and no generic "New console".

| Command | Runs | Through |
|---|---|---|
| **Instances > Odoo shell** | `odoo-bin shell` on the instance's database | the instance's shell route: on this machine, in a container, or over ssh |
| **Run > Odoo shell...** | `odoo-bin shell` on a database the user types | Options > Python and Odoo, as Run > Odoo server |

The window has colours, history, selection, paste and the mouse, and Odoo's own shell (IPython when the instance has
it). Several can be open. Ctrl+] gives the keyboard back to the desktop.

Not in 0.3.0:

- a system shell, local or on an instance (the first version's "New console");
- consoles that outlive Turbodoo, or that are restored when it starts;
- sending code from the editor to the shell, and the assistant of section 11.

## 2. What it is and is not

- The shell runs as **Odoo's superuser** (`SUPERUSER_ID`). What the user does is rolled back when it ends, unless they
  call `env.cr.commit()`: that is Odoo 19's `odoo/cli/shell.py`.
- It is **not a sandbox**. It is Python, so `os.system` works. What it can reach on the system is what the route's
  account or container can reach: the restriction belongs to the target, as on odoo.sh, not to Turbodoo.
- Turbodoo does not write. The user does, through the shell. Turbodoo's own rule (no `records.write` by Turbodoo's
  operations, `docs/architecture/targets-and-capabilities.md`) is unchanged. A route allows the interactive shell
  only when its settings say so (section 3).

## 3. Instances > Odoo shell

### 3.1 Which routes may open one

The three shell routes (`odoo_shell`, `docker_exec`, `ssh`) gain one setting:

```json
{"name": "shell", "kind": "docker_exec", "service": "odoo", "credential": {"provider": "system"},
 "interactive": true}
```

- Without `"interactive": true`, a route stays as it is: read-only probes, no terminal.
- As for any route that runs a program, the workspace must be trusted, or the instance must be the user's own (in the
  global settings). Turbodoo refuses before starting anything, and says why.
- HTTP routes and `postgres` cannot have it.

### 3.2 The command

The same argument list as the probes (`services/shells.py`), with a terminal and without the probe's options:

| Route | Probe (today) | Interactive |
|---|---|---|
| `odoo_shell` | `[python] odoo_bin shell -d DB [-c CONFIG] --log-level=warn` | the same, without `--log-level` |
| `docker_exec`, container | `docker exec -i CONTAINER odoo shell ...` | `docker exec -it CONTAINER odoo shell ...` |
| `docker_exec`, compose | `docker compose -f FILE exec -T SERVICE odoo shell ...` | the same without `-T` |
| `ssh` | `ssh -o BatchMode=yes -o ConnectTimeout=10 -T ... HOST 'odoo-bin shell ...'` | `-t` instead of `-T` |

- The database is the instance's. Turbodoo never chooses another, and the route's settings cannot add arguments.
- When `odoo-bin shell` ends, the session ends: no shell is left behind it, local or remote.
- The environment is Turbodoo's without the route's credential variables, as for the probes. Prompts and pagers are
  not turned off, since there is a terminal.
- ssh keeps `BatchMode=yes`. The identity comes from ssh's agent and keys (provider `system`), as for the probes.

### 3.3 Opening

A confirmation names the instance, the route, the database and the whole command, and says: *"This shell runs as
Odoo's superuser. What you do is undone when it ends, unless you call `env.cr.commit()`."* Cancel is the default
button on every route: an instance is not a development checkout.

The window's title is `Odoo shell: INSTANCE (ROUTE)`. Instances > Manage connections has the setting too: the
route dialog's *Interactive Odoo shell* box, shown for shell routes.

## 4. Run > Odoo shell...

For the open folder, without an instance defined. It reuses what Run > Odoo server decides and checks
(`services/debug.py`): the interpreter and checkout of Options > Python and Odoo, the addons path, the database the
user types, the options that may not be given (passwords, another database, `-s`), and where the database server
is.

```text
PYTHON odoo-bin shell [-c CONFIG] --addons-path=... -d DATABASE [more arguments]
```

- `odoo_target` gains the subcommand. `shell` goes first, and `--db-filter` is left out, since it is for HTTP.
- The same confirmation as section 3.3. Cancel is the default button when the database server is remote or unknown.
- It opens no HTTP port: the shell starts the server with `stop=True`, and `http_spawn` is skipped (unless
  `--test-enable` is given).
- The dialog remembers its database and configuration apart from the debugger's, for the session only.

## 5. Keys

TurboFrame sends every key to the program, but about twenty of Turbodoo's shortcuts are *priority* bindings, which
Textual runs before the focused window sees the key. Tried with a console in `TurbodooApp`:

| Key in a console | Today | With the change below |
|---|---|---|
| Alt+X, Ctrl+Q, Ctrl+W, Ctrl+B, Ctrl+O, F5, F7, F12 | Turbodoo's: **Alt+X would exit** | the program's |
| F10, Alt+F, Alt+1, Ctrl+C | the program's | the program's |
| Alt+X after Ctrl+] | Turbodoo's | Turbodoo's |

The change: `TurbodooApp.check_action` refuses `command` while a console has the keyboard (focused and not
released). It is one place, and it also covers shortcuts added later. The mouse always reaches the menu bar.

The status line always says how to leave: `Ctrl+] back to the desktop · Shift+PgUp history`.

## 6. Windows and closing

- A console goes where the editors are, as Git's windows do. F5 zooms it after Ctrl+]. The strip along the bottom is
  nine rows high: too low.
- When the program ends, the window stays, with its exit status.
- Closing a window whose program is still running, or leaving Turbodoo with any, **asks once**. TurboFrame would end
  them without asking.
- Closing ends the program and what it started on this machine: `docker` and `ssh` end with it. On the other side, the
  container or the remote host ends the shell when its connection closes.

## 7. Web mode: offered

In `turbodoo --web`, both commands are offered (`CONSOLE_IN_WEB = True`). Whoever has the browser's session can open
an Odoo shell on any instance whose route allows it. Security is where it already is: web mode serves only this
machine's addresses, the session's address and cookie are its credential, and each route's `interactive` setting and
the workspace's trust decide what opens. The web mode's documentation says so.

Both commands open their windows themselves, so each checks `console_offered()`: it stays false where TurboFrame
does not allow programs (a hosted session).

## 8. Packaging

| | Adds | Binary of 0.2.1 |
|---|---|---|
| Linux x86-64 | pyavt, a 0.5 MB wheel | 24 MB |
| Windows x86-64 | pyavt 0.3 MB and pywinpty 2.1 MB | 26 MB (zip) |

- `console` joins TurboFrame's extras in `pyproject.toml`, required, as `web` is. `packaging/turbodoo.spec` collects
  `avt`, and `winpty` on Windows. Both have wheels for every platform Turbodoo is released for.
- **Licenses**: both carry compiled Rust parts whose notices the binary must ship (TurboFrame's
  `docs/third-party.md`, "The console in a frozen binary", lists them). They go in a file that travels in the
  binary and in every archive and package. The release job compares that list with the wheels' SBOMs and fails if
  they differ.
- **To check in the binary**: on Linux, a one-file PyInstaller program sets `LD_LIBRARY_PATH` to its own unpacked
  libraries, and its children inherit it. `odoo-bin`, `docker` or `ssh` could then load the wrong ones. Nothing in
  Turbodoo or TurboFrame restores it, so the console's environment must, from `LD_LIBRARY_PATH_ORIG`. Whether git and
  the debugger need the same is checked in the same step.

## 9. Steps

One pull request each. A step starts when the one before is merged.

1. **TurboFrame 0.5.3**: done. It is in Turbodoo 0.2.1: consoles start on the Pythons uv installs.
   Steps 2, 3 and 4: done (#54, #55, #56).
2. **The console in Turbodoo**: the extra, the keys, the status line, the windows, asking before closing, web mode;
   with Run > Odoo shell as the first command.
3. **Instances > Odoo shell**: the `interactive` setting, its validation and trust, the three argument lists, the
   confirmation.
4. **Packaging**: the spec, the licenses, the environment, and a check that the binary opens a console, on Linux and
   Windows.
5. **Documentation**: a wiki page with its pictures, the instance settings, the keyboard reference, web mode, the
   release notes.

## 10. Tests

| Level | What |
|---|---|
| Unit | the three interactive argument lists; `interactive` refused on other routes and without trust; the refused options; the environment |
| Pilot | section 5's keys, before and after Ctrl+]; closing asks; both commands in web mode |
| Journey (AT) | Odoo shell through each route with fake `odoo-bin`, `docker` and `ssh` on `PATH`: the confirmation, the window, its end |
| Real terminal (RT) | open an Odoo shell (fake), type, Ctrl+], close: no process left |
| Binary | the same on the packaged Linux binary; on Windows, that it starts and answers |

The full suites and anything with a browser run in CI. Locally, only what a step changes, one job at a time. A real
Odoo shell is tried once by hand on a throwaway database, locally and in a container. No other server is used.

## 11. After 0.3.0: an assistant on top of the shell

Direction, not design: each item needs its own design and the owner's OK.

The first step, models and fields at hand in the shell, is designed in [shell-assistant.md](shell-assistant.md).

- **A visual assistant** that helps build the code to run: pick a model, a domain, the fields, a method, and see the
  Python it makes (`env['res.partner'].search([...])`) before sending it to the shell.
- **A notebook**, as Jupyter: cells run in one Odoo shell, each with its output, and the session keeps its memory
  (variables, `env`, records found) while the shell lives. Cells could be saved per instance and run again.

What 0.3.0 keeps open for it:

- The shell's session is its own object, apart from the window, so something other than a terminal can send it code
  and read what comes back later.
- Running cells needs a structured channel: code in, output and errors out, each cell's end known. A terminal's
  screen does not give that. The notebook would run its own Odoo shell for it, on the same routes and with the same
  `interactive` permission, rather than parse the terminal.
- The rule of section 2 stays: the user decides what runs and what is committed; the assistant only writes code for
  the user to read and send.

## 12. Decisions taken

| | Decision |
|---|---|
| What the console runs | only `odoo-bin shell`, never a system shell |
| A generic local terminal | not in 0.3.0 |
| docker and ssh | in 0.3.0, through the instance's routes |
| Permission | per route, `"interactive": true`, in a trusted workspace or for the user's own instances |
| Web mode | offered |
| Closing with a program running | ask once, always |
| Dependencies | always included |
