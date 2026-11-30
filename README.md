# turbodoo

**A keyboard-first terminal workbench for Odoo development and technical
operations**, in the spirit of the Borland IDEs: overlapping windows,
drop-down menus, dialogs, and a status line that always shows the next key.

Turbodoo is an independent IDE for Odoo development, at an early stage. Open
a folder of addons, browse and manage its files, unfold a Python file into its
models, fields and methods, edit with syntax highlighting, and find and replace
in a file or across the folder. You can also work with Git, get Python
completion, navigation, references and diagnostics from a language server that
reads your Odoo source, and debug Python scripts or a local Odoo server with
breakpoints, steps, the call stack and variables. File > New Odoo module
generates a new Odoo 19 or 20 module after a preview, and Add model and Add
fields extend an existing one after showing the diff. New features arrive in
small, reviewed increments.

![The desktop: Explorer with an Odoo model unfolded, the editor, the Outline and Find in files](docs/images/desktop.png)

## Install

Turbodoo needs Python 3.11 or later. To install it from a clone of this
repository, in an isolated environment:

```sh
python -m venv .venv
.venv/bin/pip install .          # Windows: .venv\Scripts\pip install .
```

`pipx install .` and `uv tool install .` work as well.

Python intelligence needs [basedpyright](https://docs.basedpyright.com), the
language server, which brings its own Node.js; the debugger needs
[debugpy](https://github.com/microsoft/debugpy). Install Turbodoo with both:

```sh
.venv/bin/pip install ".[python]"     # or: uv tool install ".[python]"
```

or install `basedpyright` into the project's own virtual environment.
`.[keyring]` adds the OS secure store for connection secrets. Any
`basedpyright-langserver` or `pyright-langserver` on the `PATH` works too.
Without one, Turbodoo works as before and says how to install it. debugpy
runs from Turbodoo's own environment and debugs programs of any Python 3.8+
interpreter: the program's environment needs nothing installed.

## Use

```sh
turbodoo ~/src/my-addons # the interface, with a folder of addons open (also: turbodoo tui PATH)
turbodoo path/to/model.py  # that file, in the folder of its addons
turbodoo                 # the interface, nothing open yet (File > Open Folder, Ctrl+O)
turbodoo addons PATH     # the Odoo addons in a folder: manifests, file groups, problems
turbodoo addons PATH --json [--files]  # the same, as JSON (every file with --files)
turbodoo models PATH     # the Odoo models of those addons, by module (static: from the source)
turbodoo models PATH sale.order --depth 2 [--incoming] [--json]  # one model: fields, extenders, relations
turbodoo about           # what Turbodoo is and what it runs on
turbodoo about --json    # the same, as JSON
turbodoo workspace init [DIR]           # create DIR/.turbodoo/settings.json: a workspace
turbodoo workspace show [DIR] [--json]  # its sources and instances, and the global ones
turbodoo workspace trust [DIR]          # let its shell, docker and ssh routes run programs
turbodoo instance info NAME [--workspace DIR] [--json]   # version, database and user of each route
turbodoo instance models|modules NAME [--offset N] [--limit N]
turbodoo instance fields NAME MODEL
turbodoo --version
turbodoo --help
```

To resolve `from odoo import ...` and `odoo.addons.<name>` against real
source, tell Turbodoo where it is, on the command line or in **Options >
Python and Odoo** (kept in the workspace when one is open, else for the session):

```sh
turbodoo ~/src/my-addons --python ~/venvs/odoo19 --odoo ~/src/odoo \
    --enterprise ~/src/enterprise --addons ~/src/my-addons --addons ~/src/oca-web
```

- `--python`: the interpreter, or its virtual environment (default: the
  folder's `.venv`, else the active one).
- `--odoo`: the Odoo Community checkout, the folder with `odoo/` and `addons/`.
- `--enterprise`: the Enterprise addons folder.
- `--addons`: a folder of custom addons; repeat it for more.

No database, no running Odoo and no connection are needed: the language
server only reads the files. Only the debugger's Odoo server (below) starts
Odoo, on a database you name.

The desktop has the **Explorer** at the left, the **editors** in the middle
and the **Outline** of the active file at the right.

- **Explorer**: Enter (or a double click) opens a file, or opens and closes a
  folder. Right, Space or a click on `►` unfolds a folder, or a Python file
  into its symbols: `M` a model with its `_name` or `_inherit`, `F` a field
  (`author_id: Many2one → res.partner`), `m` a method with its `@api`
  decorators, `C` a class, `f` a function. Enter on a symbol opens the file at
  that line. Typing filters the tree. **Ins** new file, **F7** new folder,
  **F2** rename, **Del** delete (with confirmation), **Ctrl+X / Ctrl+C /
  Ctrl+V** cut, copy and paste, **Ctrl+R** refresh, **Alt+F10** or a right
  click the local menu (also *Move to...*); drag a file onto a folder to move
  it. Open editors follow a renamed or moved file. Nothing is created, moved
  or deleted outside the open folder. An Odoo addon's folder is marked `♦`
  with its manifest's version; with the bar on it, the status line sums the
  addon up (name, dependencies, files by group, the first problem).
- **Addon inventory** (`turbodoo addons PATH`, and the Explorer's marks): the
  addons under a folder of addons, a repository or one addon, found by their
  `__manifest__.py`, at most four folders down. A manifest is read as a
  literal with `ast.literal_eval` and never run; one that is not a literal
  (a call, a name) is reported, not executed. For each addon: its name,
  version, dependencies, `data`, `demo` and `assets`, its files grouped
  (python, tests, xml, csv, security, static, i18n, other), and diagnostics
  with stable codes: a manifest that is not Python, not a literal or not a
  dict, a missing `name` or `__init__.py`, a key of the wrong type, a listed
  file that is not there, an addon inside an addon, an `__openerp__.py`-only
  folder, a nested git repository, a folder that cannot be listed, two
  addons with one name, and dependencies that are not in the folder (an
  `info`: they may be in another addons path). It checks structure, not
  whether Odoo will install the module. No server is needed and nothing is
  written.
- **Odoo models** (**Window > Odoo models**, and `turbodoo models PATH
  [MODEL]`): the models of the open folder's addons, read from their Python
  with `ast` (never imported or run) in the background. The window lists the
  modules, each with the models it defines (`M`) and extends (`E`); typing
  filters by module, technical name or description. Right unfolds a model:
  its fields (type, comodel, related, compute, inverse, the module whose
  declaration counts, in the addons' dependency order), the fields it copies
  from its `_inherit` parents, the addons that extend it, its relations
  (relational fields, `_inherits`, parents), each unfolding once more into
  the target's relations (two steps at most: a neighbourhood, never the whole
  graph), the fields of other models that point to it, and what stayed
  unresolved. Enter on a model, a field, an extension or a relation opens
  the source at that line; Ctrl+R reads the folder again. `_name`,
  `_inherit` (a string or a list), `_inherits`, `_description`, abstract and
  transient models and Python subclasses of model classes are understood.
  Static reading has limits, and they are shown rather than guessed: a model
  that is only extended (its definition is in an addon outside the folder:
  open the Odoo checkout, or a folder holding both, to resolve `base`), a
  comodel, parent or `_inherits` target that is not there, and an `_name`
  computed at import time. Tests, migrations and files that never mention
  `_name` or `_inherit` are not parsed; Odoo Community 19's 640 addons are
  read in about 5 seconds.
- **Editor**: highlighting for Python, XML, HTML, JavaScript, CSS, SCSS and
  others, with QWeb's `<t>` and `t-*` directives marked in XML and HTML (SCSS
  uses the CSS grammar: its `$variables` are coloured, its syntax is not
  flagged as errors), indentation kept on Enter, undo and redo. The bottom
  border shows `*` for unsaved changes and the line and column, Borland style.
- **Outline**: the active file's symbols, redone as you type and following
  the cursor. Enter or a double click goes to the declaration. Python: models,
  fields, methods. XML: `R` records with their model, `V` views with the view
  they inherit, `X` actions, `U` menus, `T` templates (`<template>` and
  `t-name`). JavaScript: `O` OWL components with their `static template`,
  classes, methods, functions, `P` patches, `+` registry additions. CSS and
  SCSS: `S` selectors, `$` variables, `@` mixins and at-rules.
- **Odoo references** (F12 or Ctrl+click in XML, HTML and JavaScript; F12 on
  a manifest's file lists): an `inherit_id`, `ref`, `parent`, `action`,
  `groups`, `t-call`, `t-inherit` or a component's `static template` goes to
  its declaration; a manifest's `data` or `assets` entry opens its file, and a
  glob lists the files it matches. Modules are looked up in the open folder
  and the configured Odoo roots; what is not there is said in a message,
  never guessed. Alt+Left comes back. The demo addons in
  `tests/fixtures/addons` (`turbodoo tests/fixtures/addons`) show all of it.
- **Search**: Find and Replace in the file (case, whole words, regular
  expressions, direction, origin, prompt on replace, change all), and **Find
  in files** across the folder (git's file list when it is a repository; at
  most 20,000 files, 2,000 matches and 20 seconds), with a results window
  where Enter opens the match.
- **Dialogs**: the file and folder dialogs navigate folders, filter as you
  type, show the folder and each entry's size and date, and remember what was
  typed (Down opens an input line's history).
- **Themes**: Options > Colors previews and chooses among Turbo Pascal,
  Turbo C, Free Pascal, Modern dark and five Phosphor themes, and the colour
  depth (automatic, true colour, 256, 16). The choice, the histories and the
  file marks (Options > File type marks) are kept in
  `~/.config/turbodoo/preferences.json`. `turbodoo PATH --palette NAME
  --colors DEPTH` overrides them for one run.
- **Git**: when the folder is in a repository, the Explorer marks changed files
  (`M`, `A`, `?`...) and the folders that hold them, and its bottom border shows
  the branch and how many files changed; editors mark changed lines in their
  gutter. **Git > Changes** lists the staged, changed and untracked files with
  the diff of the one under the bar (S: side by side or unified); Space stages
  or unstages, Enter opens the file, Ctrl+K commits. **Commit** asks for a
  message (Ctrl+Enter or Ctrl+J commits, Esc cancels). **History** shows the
  commits with their graph and details; Enter shows a commit's diff. **Diff of
  the file** and **File history** work on the file being edited. The state is
  read again in the background after saves, after every Git action and every
  few seconds. This first slice never discards changes, amends, switches,
  merges or deletes branches, stashes, or talks to a remote.
- **Python intelligence** (through basedpyright): completions open as you
  type (Ctrl+Space, Ctrl+N or Edit > Complete asks), with the documentation of the selected one beside
  the list, and a call's signature over the line. **F12** (or **Ctrl+click**,
  where the terminal reports Ctrl with the mouse) goes to a definition, also
  into the configured Odoo source; **Alt+Left** comes back. **Shift+F12**
  lists the references, **Ctrl+F1** shows what the server knows about a name.
  Errors and warnings are underlined, the one under the cursor is in the status
  line, and **Window > Problems** lists them. `odoo.addons.<name>` resolves
  into Community, Enterprise and the custom folders (the first folder that has
  an addon wins, as in `addons_path`). Odoo's ORM is dynamic, so one check
  is off: attribute access (a model's fields come from every addon that
  inherits it). Type errors stay visible: wrong arguments, assignments, return
  types, operators, `None` where a value is needed. Only four Odoo idioms the
  analyser misreads are left out: `fields.Selection([...])` (Odoo 19's untyped
  `SENTINEL` default), `_inherit = "model"` as a string, `records.mapped(...)`
  passed on as a list, and an empty field's `False` passed where a `str` or an
  `int` is expected. `self.env["model"]` is a bare `BaseModel` to the
  server: its fields and methods from other addons are not known. The server
  starts with the first Python file and stops with Turbodoo.
- **Debugger** (through debugpy and the Debug Adapter Protocol): **Ctrl+F8**
  or a click on a line number sets or removes a breakpoint (red bar).
  **Ctrl+F9** runs the active Python file with the configured interpreter
  until a breakpoint, and goes on from one; **F7** traces into, **F8** steps
  over (both start the program stopped on its first line when it is not
  running yet), **Shift+F8** steps out; **Run > Pause** stops a running
  program where it is. The line about to run is the cyan bar. While stopped,
  the **Call stack** (Enter shows a call and its variables) and **Variables**
  windows (Locals unfolded; Enter unfolds an object, a list or a dict) take
  the Outline's place, and **Output** shows what the program prints, stderr
  and an uncaught exception's traceback included (Enter on a `File "…", line
  N` line goes there). **Ctrl+F2** (program reset) ends the program, **Run >
  Restart** starts it again. **Run > Program and arguments** debugs another
  file, with arguments and a working directory. The program never gets the
  terminal: it reads end-of-file from its standard input, so it cannot stop
  for a prompt. Exiting Turbodoo ends it too.
- **Odoo server under the debugger**: **Run > Odoo server** asks for the
  database (Turbodoo never chooses one), an optional configuration file and
  more arguments (`--http-port=8097 -u my_module`...), then shows the whole
  command and starts only on **Start**:
  `python odoo-bin [-c FILE] --addons-path=<custom>,<enterprise>,<community>/addons
  -d DB --db-filter=^DB$ ...` in the Community checkout, with the interpreter,
  Community, Enterprise and addon folders of **Options > Python and Odoo**.
  The extra arguments may not carry a password (`-w`, `--db_password`: it
  belongs in the configuration file or `~/.pgpass`) nor replace the database,
  the configuration file or the addons path (`-d`, `--db-filter`, `-c`,
  `--addons-path`, `-s`), in any form Odoo accepts: `-dprod`, `--datab=prod`,
  `-sdprod`... The confirmation shows the database's name, the configuration
  file Odoo will read (`-c`, else `$ODOO_RC`, else `~/.odoorc`) and the
  database server, found as Odoo finds it: `--db_host`, then `PGHOST`, then
  the file's `db_host`, then `PGHOSTADDR` and PostgreSQL's local socket. When
  that cannot be known (an unreadable file, `PGSERVICE`) the server is shown
  as **unverified**; a server that is not this computer is shown as
  **REMOTE**, with a warning, and Enter then cancels: starting needs the
  button that names the server. No password is ever read or shown. Set
  breakpoints in your addons, open a page or call a route, and Odoo stops
  there.
- **New Odoo module** (**File > New Odoo module**): choose the addons folder,
  Odoo 19 or 20, the technical and display names, the dependencies, the
  author and, optionally, a first model with its description. **Preview**
  shows every file and its text; **Generate** writes them and opens the
  model and its views in editors, with the module in the Explorer. The files
  are ordinary Odoo source: `__manifest__.py`, `__init__.py`,
  `models/__init__.py`, the model, its access rights and, if chosen,
  `views/<model>_views.xml` with list, form and search views, an action and
  menus. Odoo 19 gets `security/ir.model.access.csv`; Odoo 20, which replaced
  `ir.model.access` with `ir.access`, gets `security/ir.access.csv`. Both use
  `<list>` views. The same choices always produce the same files. Nothing is
  written outside the chosen folder, a module folder that already holds
  anything is never written into, and a file that appears between the preview and
  Generate stops it: what that generation had written is removed again.
  The initial model is a new model (`_name`), not an extension of an existing
  one (`_inherit`). Its generated access rights give internal users
  (`base.group_user`) create, read, write and delete; narrow them as needed.
- **Add model to module** (**File** menu, or the Explorer's local menu on a
  module): a new model (`_name`) or an extension (`_inherit`; **Models...**
  lists the models of the module's dependencies when their folders are
  found, otherwise type the name). It creates `models/<model>.py`, appends
  its import to `models/__init__.py`, and for a new model appends the access
  row (Odoo 19 `ir.model.access.csv`, Odoo 20 `ir.access.csv`, the series
  read from the manifest's version, else chosen) and, optionally, views, an
  action and a menu under the module's top menu; the manifest's `data` gets
  the new files.
- **Add fields** (**File** menu, or the local menu on a model's file or
  class): Char, Text, Integer, Float, Boolean, Date, Datetime, Selection,
  Many2one, One2many (with its inverse), Many2many, related, and computed
  with an `@api.depends` method stub. They go after the class's last field;
  optionally also after the last field of the model's form and list view
  when the module has exactly one of each (otherwise the preview says they
  were left alone).
- Both show every change as a **unified diff** before **Apply**. Edits are
  minimal (a line appended, an entry inserted, lines after a located field),
  computed from the files' text and parsed again (`ast`, ElementTree, CSV,
  `literal_eval` for the manifest). A file that cannot be edited exactly,
  such as a manifest whose `data` is not a literal list, is refused with the
  reason. Apply writes only if every file is still byte-identical to the
  preview (hash check) and the edited ones are saved atomically; a file with
  unsaved changes in an editor stops it, and open editors show the new text.
- **Workspace** (**Instances > Workspace**): a folder with
  `.turbodoo/settings.json`, found at or above the folder you open (or named
  with `turbodoo tui --workspace DIR`). It holds non-secret settings only: its
  name, its addon folders, its Odoo instances and their access routes, and
  the Python setup of Options > Python and Odoo, which is saved there (paths
  inside the workspace stay relative). Your own instances and the list of
  trusted workspaces are in `~/.config/turbodoo/settings.json`. A malformed
  file, an unknown key or anything that looks like a secret is reported with
  the file and the setting, never ignored; saves are validated first and
  atomic. The format and the rules are in
  [docs/architecture/targets-and-capabilities.md](docs/architecture/targets-and-capabilities.md),
  section 3.
- **Connections** (**Instances > Manage connections**): add, edit, remove
  and test named Odoo instances and their routes (the JSON-2 API, an
  `odoo-bin shell`, docker, ssh), and choose for each one where it is saved
  (the workspace, shared with the folder, or your global settings, private)
  and where its secret comes from: **this session only** (asked without
  echo, kept in memory until Turbodoo exits), the **OS secure store**
  (install `turbodoo[keyring]`; without it, or with only an insecure
  backend, Turbodoo says so and never falls back to a file), an
  **environment variable** you name (for automation), or **system** for
  shell routes (docker permissions, your ssh agent). Secrets never go into
  settings, messages or logs. An encrypted vault is planned.
- **Instances** (**Instances > Inspect instance**, `turbodoo instance`):
  read-only metadata of a running Odoo 19 or 20 through its **JSON-2 API**
  and an API key: the version, the database and the key's user, then the
  models, a model's fields and the modules, a bounded page at a time.
  Errors say what happened (`authentication`, `access_denied`,
  `api_unavailable`, `network`, `unsupported`...), never with the key. Tried
  on a local Odoo 19.0; Odoo 20 is implemented from its source and not yet
  run against. No record is ever written. The API needs an Odoo plan that
  includes it (on Odoo Online, the Custom plan).
  The same instance may also be reached through an **`odoo-bin shell`** on
  this machine, **docker** (`docker exec` or `docker compose exec`) or
  **ssh** (your agent and configuration, `BatchMode`: never a password
  prompt): `instance info` then reports the version, database and user of
  each route and whether they agree, and `instance modules --route shell`
  lists the modules through it. These routes run programs that the settings
  name, so they run only in a workspace you trusted (`turbodoo workspace
  trust`, or Instances > Workspace), or for your own global instances.
  The local shell route was tried on Odoo 19.0; docker and ssh only with
  test stand-ins.
- **Windows**: Tile and Cascade arrange the editors, F5 zooms, F6 and
  Shift+F6 cycle, Alt+1..9 go to a window by its number.
- **Safety**: Turbodoo asks before closing or exiting with unsaved changes,
  and before overwriting a file that another program changed. It refuses to
  open non-UTF-8 or binary files rather than risk rewriting them. Saving
  replaces the file atomically. Deleting a file with unsaved changes in a
  window warns first and keeps the window. Saving a source file never touches
  an Odoo database.

| Key | Action |
|---|---|
| Ctrl+O, F3 | File > Open Folder, Open File |
| F2, Ctrl+S | File > Save (in the Explorer, F2 renames) |
| Ctrl+F, Ctrl+R, Ctrl+L | Search > Find, Replace, Search again (in the Explorer, Ctrl+R refreshes) |
| Shift+F2 | Search > Find in files (also Ctrl+Shift+F) |
| Ctrl+G | Search > Go to line |
| F12, Ctrl+click | Search > Go to definition |
| Shift+F12 | Search > Find references |
| Ctrl+F1 | Search > Symbol information |
| Alt+Left | Search > Go back |
| Ctrl+Space, Ctrl+N | Edit > Complete (Ctrl+N where the terminal does not pass Ctrl+Space on) |
| Ctrl+F9 | Run > Run (debug to the next breakpoint; go on from one) |
| F7, F8, Shift+F8 | Run > Trace into, Step over, Step out |
| Ctrl+F2 | Run > Program reset (end the program being debugged) |
| Ctrl+F8, a click on a line number | Run > Toggle breakpoint |
| Ctrl+F3 | Run > Call stack |
| Ctrl+Z, Ctrl+Y, Ctrl+X, Ctrl+C, Ctrl+V, Ctrl+A | undo, redo, cut, copy, paste, select all |
| Ctrl+B, Alt+L | Window > Explorer, Window > Outline |
| Alt+G | the Git menu: Changes, Commit, History, Diff of the file, File history |
| F5, F6, Shift+F6, Alt+1..9 | zoom, next and previous window, the window of that number |
| F10, Alt+letter | the menu bar, the menu of that letter |
| F1 | Help > About |
| Alt+F3, Ctrl+W | close the active window |
| Alt+X | exit |
| Esc / Enter / Tab | in a dialog: cancel / the default button / the next control |

![Options > Colors: each theme is previewed as it is chosen](docs/images/colors.png)

![The file dialog: folders, filter, history, the folder and the entry's details](docs/images/file-dialog.png)

![The Explorer's local menu](docs/images/explorer-menu.png)

![Git > Changes: staged, changed and untracked files, the diff side by side](docs/images/git-changes.png)

![Git > History: the commits, the focused one's details](docs/images/git-history.png)

![Completion in a custom model: Odoo's field classes, with the documentation from the Odoo source](docs/images/lsp-completion.png)

![F12 on models.Model: the definition in Odoo Community's odoo/orm/models.py](docs/images/lsp-definition.png)

![Shift+F12: the references to a field](docs/images/lsp-references.png)

![Ctrl+F1 on a field type: its signature and documentation](docs/images/lsp-hover.png)

![An undefined name underlined, its message in the status line, and Window > Problems](docs/images/lsp-problems.png)

![Options > Python and Odoo](docs/images/lsp-setup.png)

![Stopped at a breakpoint: the cyan bar, the call stack, a variable unfolded, the output so far](docs/images/debug-script.png)

![Run > Odoo server: the target, the one database and the whole command, before it starts](docs/images/debug-odoo-confirm.png)

![Odoo stopped in a custom addon's route: the call stack through Odoo's HTTP layer, the recordset in Variables, Odoo's log in Output](docs/images/debug-odoo.png)

![File > New Odoo module: the addons folder, the Odoo series, the names, the dependencies and a first model](docs/images/new-module-wizard.png)

![The preview: every file of the module and its text, before anything is written](docs/images/new-module-preview.png)

Exit codes are stable:

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | the command failed (for example, the interface needs an interactive terminal) |
| 2 | usage error |
| 130 | interrupted |

## Develop

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q
```

The source is in layers:

- `turbodoo.core`: pure Python, standard library only.
- `turbodoo.services`: the operations that every interface calls.
- `turbodoo.cli` and `turbodoo.tui`: the interfaces.

`tests/test_layers.py` checks that the core and the services never import an
interface or a UI library.

## License

Turbodoo is free software, licensed under the **GNU General Public License,
version 3 or (at your option) any later version** (`GPL-3.0-or-later`). See
[LICENSE](LICENSE). Every source file carries an
`SPDX-License-Identifier: GPL-3.0-or-later` header.

Some files are adapted from [Divide](https://github.com/divengine/divide)
(GPL-3.0-or-later). Each one names its source file and commit, and all of them
are listed in [docs/third-party.md](docs/third-party.md). Turbodoo does not
depend on Divide.
