# turbodoo

**A keyboard-first terminal workbench for Odoo development and technical
operations**, in the spirit of the Borland IDEs: overlapping windows,
drop-down menus, dialogs, and a status line that always shows the next key.

Turbodoo is at an early stage. Its first feature is an **IDE for Odoo
addons**: open a folder, browse and manage its files, unfold a Python file
into its models, fields and methods, edit with syntax highlighting, find and
replace in a file or across the folder, work with Git, and get Python
completion, navigation, references and diagnostics from a language server
that reads your Odoo source. Its desktop (themes, dialogs, Explorer, search,
Git, the language-server client) is adapted from
[Divide](https://github.com/divengine/divide). More arrives in small, reviewed
increments: debugging next. The design is in
[docs/architecture/reuse-study.md](docs/architecture/reuse-study.md).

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
language server, which brings its own Node.js. Install Turbodoo with it:

```sh
.venv/bin/pip install ".[python]"     # or: uv tool install ".[python]"
```

or install `basedpyright` into the project's own virtual environment. Any
`basedpyright-langserver` or `pyright-langserver` on the `PATH` works too.
Without one, Turbodoo works as before and says how to install it.

## Use

```sh
turbodoo ~/src/my-addons # the interface, with a folder of addons open (also: turbodoo tui PATH)
turbodoo path/to/model.py  # that file, in the folder of its addons
turbodoo                 # the interface, nothing open yet (File > Open Folder, Ctrl+O)
turbodoo about           # what Turbodoo is and what it runs on
turbodoo about --json    # the same, as JSON
turbodoo --version
turbodoo --help
```

To resolve `from odoo import ...` and `odoo.addons.<name>` against real
source, tell Turbodoo where it is, on the command line or in **Options >
Python and Odoo** (for the session):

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
server only reads the files.

The desktop has the **Explorer** at the left, the **editors** in the middle
and the **Outline** of the active Python file at the right.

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
  or deleted outside the open folder.
- **Editor**: Python highlighting (XML, JavaScript, CSS and others too),
  indentation kept on Enter, undo and redo. The bottom border shows `*` for
  unsaved changes and the line and column, Borland style.
- **Outline**: the active file's symbols, redone as you type and following
  the cursor. Enter or a double click goes to the declaration.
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
  type (Ctrl+Space asks), with the documentation of the selected one beside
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
| Ctrl+Space | complete the name under the cursor |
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
