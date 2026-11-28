# turbodoo

**A keyboard-first terminal workbench for Odoo development and technical
operations**, in the spirit of the Borland IDEs: overlapping windows,
drop-down menus, dialogs, and a status line that always shows the next key.

Turbodoo is at its first foundation (0.1.0). It has a command line and a
Turbo Vision interface, but **no Odoo features yet**. These are planned in
small, reviewed increments. The design is in
[docs/architecture/reuse-study.md](docs/architecture/reuse-study.md).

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
turbodoo                 # the terminal user interface (also: turbodoo tui)
turbodoo about           # what Turbodoo is and what it runs on
turbodoo about --json    # the same, as JSON
turbodoo --version
turbodoo --help
```

In the interface:

| Key | Action |
|---|---|
| F10 | the menu bar (Left/Right to walk it, Enter or Down to open a menu) |
| Alt+F, Alt+W, Alt+H | the File, Window and Help menus |
| F1 | Help > About |
| Alt+F3 | close the active window |
| Alt+X | exit |
| Esc / Enter / Tab | in a dialog: cancel / the default button / the next control |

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
