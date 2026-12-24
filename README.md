# turbodoo

**An IDE for Odoo development, in the terminal**, in the spirit of the Borland IDEs: overlapping windows,
drop-down menus, dialogs, and a status line that always shows the next key.

Turbodoo is an independent IDE for Odoo addons. Open a folder of addons, edit Python, XML, JavaScript and
SCSS, complete and navigate Python through a language server that reads your Odoo source, debug scripts and
a local Odoo server, generate and extend modules after a preview of every change, and explore the models of
a whole Odoo tree, without leaving the terminal: over SSH, inside tmux, on the server where the addons live.

![Turbodoo in under a minute: the Explorer marks each addon, a Python file unfolds into its models and fields, the editor and the Outline, then Window > Odoo models](https://raw.githubusercontent.com/wiki/divengine/turbodoo/images/tour.gif)

The manual is the [wiki](https://github.com/divengine/turbodoo/wiki).

## What it does

- **The desktop**: an Explorer that marks each addon with its manifest's version and unfolds Python files
  into models, fields and methods; editors with highlighting for Python, XML (QWeb marked), HTML,
  JavaScript, CSS and SCSS; an Outline of the active file; Find, Replace and Find in files; Git changes,
  diffs, commits and history. ([The Desktop](https://github.com/divengine/turbodoo/wiki/The-Desktop),
  [Git](https://github.com/divengine/turbodoo/wiki/Git))
- **Python intelligence** through basedpyright, with your Odoo Community, Enterprise and custom addons:
  completion (Ctrl+Space, Ctrl+N or Edit > Complete), signatures, F12 into Odoo's source, references, hover
  and diagnostics. ([Python Intelligence](https://github.com/divengine/turbodoo/wiki/Python-Intelligence))
- **Debugging** through debugpy: breakpoints, steps, the call stack and variables, for a script or a local
  Odoo server on a database you name, after a confirmation that shows the whole command.
  ([Debugging](https://github.com/divengine/turbodoo/wiki/Debugging))
- **Odoo shell**: Odoo's own `odoo-bin shell` in a window beside the editors, on a database you name
  (Run > Odoo shell) or on an instance through a shell route you allowed (Instances > Odoo shell, also through
  docker or ssh). Every key is the shell's until Ctrl+]; then Ctrl+Space picks a model or field, walking its
  relations, and writes its name at the prompt. ([Odoo Shell](https://github.com/divengine/turbodoo/wiki/Odoo-Shell))
- **OQL**: SQL-like queries over an instance's models through its JSON-2 API, under the API user's rights:
  `SELECT name, country_id.code FROM res.partner WHERE ...`, JOINs along relations, GROUP BY with counts and
  sums. `.oql` files get colours, problems and completion of models and fields; Instances > OQL console shows
  the results in a table that pages, sorts and filters. UPDATE, INSERT and DELETE run only on routes you allowed,
  each after a preview of the records it touches, with a journal and Undo.
  ([OQL](https://github.com/divengine/turbodoo/wiki/OQL))
- **Odoo RAD**: File > New Odoo module writes an Odoo 19 or 20 module after previewing every file; Add
  model and Add fields change an existing module only after showing the diff, and only if the files are
  still as previewed. ([New Odoo Module](https://github.com/divengine/turbodoo/wiki/New-Odoo-Module),
  [Add Models and Fields](https://github.com/divengine/turbodoo/wiki/Add-Models-and-Fields))
- **Controllers and OWL components**: File > Add controller (a route with its type, auth and methods) and
  Add OWL component (script, template, style, the manifest's assets, optionally a client action with its
  menu), for Odoo 19 and 20, with the same diff preview and stale-file refusal.
  ([Controllers and OWL Components](https://github.com/divengine/turbodoo/wiki/Controllers-and-OWL-Components))
- **Understanding a code base**: `turbodoo addons` reads every manifest without running it;
  Window > Odoo models (and `turbodoo models`) shows each model's fields, extensions and relations across
  the addons, from the source. ([Addon Inventory](https://github.com/divengine/turbodoo/wiki/Addon-Inventory),
  [Odoo Models](https://github.com/divengine/turbodoo/wiki/Odoo-Models))
- **Frontend files**: an Outline of XML records, views, templates, OWL components and stylesheets; F12 from
  an `inherit_id`, `ref`, `t-call` or a component's template to its declaration.
  ([Frontend Files](https://github.com/divengine/turbodoo/wiki/Frontend-Files))
- **Workspaces and instances**: non-secret settings in `.turbodoo/settings.json`; named Odoo instances
  reached through the JSON-2 API, an `odoo-bin shell`, docker or ssh, each route with its own credential,
  never written to a file; inspection of a running Odoo.
  ([Workspaces](https://github.com/divengine/turbodoo/wiki/Workspaces),
  [Connections and Instances](https://github.com/divengine/turbodoo/wiki/Connections-and-Instances))
- **Live models**: in Window > Odoo models, Ctrl+E reads the models of an instance with a JSON-2 route
  (`ir.model`, and a model's fields when it is unfolded), alone or compared with the folder: what only the
  source has (a module not installed or not upgraded), what only the instance has, and what the instance
  refused to say, marked apart. Read-only: no record is read, nothing is written.
  ([Odoo Models](https://github.com/divengine/turbodoo/wiki/Odoo-Models))

Planned and not here yet: JavaScript and XML language servers, an encrypted vault for secrets, environment
comparison and migration assistance.

## Install

Linux and Windows are the supported platforms. Each [release](https://github.com/divengine/turbodoo/releases) has a
standalone binary for both (with nothing else to install), Linux packages (deb, rpm, apk, Arch, AppImage), a Windows installer,
and the Python wheel. As a Python package (3.11 or later), with the language server and the debugger:

```sh
uv tool install 'turbodoo[python] @ git+https://github.com/divengine/turbodoo'
```

From a clone: `tools/install.sh` (an editable install in `.venv`, linked as `~/.local/bin/turbodoo`).
See [Installation](https://github.com/divengine/turbodoo/wiki/Installation).

## Use

```sh
turbodoo ~/src/my-addons                  # the interface, with a folder of addons open
turbodoo ~/src/my-addons --python ~/venvs/odoo19 --odoo ~/src/odoo \
    --enterprise ~/src/enterprise --addons ~/src/my-addons   # with your Odoo source for the language server
turbodoo addons ~/src/my-addons [--json]  # the addons, read without running their manifests
turbodoo models ~/src/odoo sale.order     # a model's fields, extensions and relations, from the source
turbodoo workspace init|show|trust [DIR]  # a workspace's settings
turbodoo instance info NAME               # a configured Odoo instance, read-only
turbodoo --web 127.0.0.1:8000 ~/src/my-addons   # the same interface in a web browser on this machine
```

F10 opens the menus; Alt+X exits. See [Getting Started](https://github.com/divengine/turbodoo/wiki/Getting-Started),
the [Command Line](https://github.com/divengine/turbodoo/wiki/Command-Line), the
[Keyboard Reference](https://github.com/divengine/turbodoo/wiki/Keyboard-Reference) and
[Web Mode](https://github.com/divengine/turbodoo/wiki/Web-Mode).

## Develop

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev,python]" -r acceptance/requirements.txt
.venv/bin/python -m pytest -q                                  # unit and integration tests
.venv/bin/python -m pytest -v acceptance/journeys acceptance/terminal   # acceptance and real terminal
```

The source is in layers: `turbodoo.core` (pure Python, standard library only), `turbodoo.services` (the
operations every interface calls) and the interfaces, `turbodoo.cli` and `turbodoo.tui`;
`tests/test_layers.py` checks that the core and the services never import an interface. The acceptance
scenarios are in [docs/acceptance-catalogue.md](docs/acceptance-catalogue.md) and the method in
[docs/acceptance-testing.md](docs/acceptance-testing.md); CI runs them on every change. The contract for
workspaces, instances, routes and capabilities is
[docs/architecture/targets-and-capabilities.md](docs/architecture/targets-and-capabilities.md). Releases
follow [releases/README.md](releases/README.md); the pictures of the wiki and of `docs/images` are made by
`tools/wiki_shots.py` and `tools/screencast.py`, on synthetic demo addons, and checked to show no local path, user
name or Git identity (`TURBODOO_SHOTS_TMP=/var/tmp` where /tmp is short of space).

## License

Turbodoo is free software, licensed under the **GNU General Public License, version 3 or (at your option)
any later version** (`GPL-3.0-or-later`). See [LICENSE](LICENSE). Every source file carries an
`SPDX-License-Identifier: GPL-3.0-or-later` header.

Some files are adapted from [Divide](https://github.com/divengine/divide) (GPL-3.0-or-later). Each one
names its source file and commit, and all of them are listed in [docs/third-party.md](docs/third-party.md).
Turbodoo does not depend on Divide.
