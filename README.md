# turbodoo

**A keyboard-first terminal workbench for Odoo development and technical
operations**, in the spirit of the Borland IDEs: overlapping windows,
drop-down menus, dialogs, and a status line that always shows the next key.

Turbodoo is at an early stage. Its first feature is an **editor for Odoo
addons**: open a folder, browse it, unfold a Python file into its models,
fields and methods, edit with syntax highlighting, and save. More arrives in
small, reviewed increments: language-server navigation and completion next,
then debugging. The design is in
[docs/architecture/reuse-study.md](docs/architecture/reuse-study.md).

![The Explorer unfolds a Python file into its Odoo model, fields and methods](docs/images/ide-1-explorer.png)

## Install

Turbodoo needs Python 3.11 or later. To install it from a clone of this
repository, in an isolated environment:

```sh
python -m venv .venv
.venv/bin/pip install .          # Windows: .venv\Scripts\pip install .
```

`pipx install .` and `uv tool install .` work as well.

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

The desktop has the **Explorer** at the left, the **editors** in the middle
and the **Outline** of the active Python file at the right.

- **Explorer**: Enter (or a double click) opens a file, or opens and closes a
  folder. Right, Space or a click on `►` unfolds a folder, or a Python file
  into its symbols: `M` a model with its `_name` or `_inherit`, `F` a field
  (`author_id: Many2one → res.partner`), `m` a method with its `@api`
  decorators, `C` a class, `f` a function. Enter on a symbol opens the file at
  that line. Left folds, or goes up.
- **Editor**: Python highlighting (XML, JavaScript, CSS and others too),
  indentation kept on Enter, undo and redo. A `*` in the title marks unsaved
  changes, next to the cursor's line and column.
- **Outline**: the active file's symbols, redone as you type and following
  the cursor. Enter or a double click goes to the declaration.
- **Safety**: Turbodoo asks before closing or exiting with unsaved changes,
  and before overwriting a file that another program changed. It refuses to
  open non-UTF-8 or binary files rather than risk rewriting them. Saving
  replaces the file atomically. Saving a source file never touches an Odoo
  database.

| Key | Action |
|---|---|
| Ctrl+O | File > Open Folder |
| F3 | File > Open File |
| F2, Ctrl+S | File > Save (Save As and Save All are in the File menu) |
| Ctrl+F, Ctrl+L | Search > Find, Search Again |
| Ctrl+G | Search > Go to Line |
| Ctrl+Z, Ctrl+Y | undo, redo |
| F6 | the next window |
| Ctrl+B, Alt+O | Window > Explorer, Window > Outline |
| F10 | the menu bar (Left/Right to walk it, Enter or Down to open a menu) |
| Alt+F, Alt+E, Alt+S, Alt+W, Alt+H | the File, Edit, Search, Window and Help menus, from the menu bar |
| F1 | Help > About |
| Alt+F3 | close the active window |
| Alt+X | exit |
| Esc / Enter / Tab | in a dialog: cancel / the default button / the next control |

![Editing a model: the field added, the file saved](docs/images/ide-3-saved.png)

![Enter in the Outline goes to the method](docs/images/ide-4-outline.png)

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
