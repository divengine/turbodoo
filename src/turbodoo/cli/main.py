# SPDX-License-Identifier: GPL-3.0-or-later
"""``turbodoo``: the command line.

Commands:

- ``turbodoo [OPTIONS] [PATH]`` or ``turbodoo tui [OPTIONS] [PATH]``: the terminal user interface, with the
  folder (or the file, in its folder) ``PATH`` open;
- ``turbodoo --web [HOST:]PORT [--res COLSxROWS|auto] [OPTIONS] [PATH]``: the same interface served to a web
  browser on this machine, each tab its own Turbodoo (TurboFrame's web mode, ``turboframe.web``);
- ``turbodoo about [--json] [--licenses [DIR]]``: what Turbodoo is and what it runs on; with ``--licenses``, the
  license texts the standalone binary carries (shown, or copied into ``DIR``);
- ``turbodoo addons [PATH] [--json] [--files]``: the Odoo addons in a folder, read without running anything;
- ``turbodoo models [PATH] [MODEL] [--json] [--depth N] [--incoming]``: their models, from the Python source;
  with MODEL, its fields, extenders and relations;
- ``turbodoo workspace show|init|trust [DIR]``: a workspace's settings (``turbodoo.cli.workspace``);
- ``turbodoo instance info|models|fields|modules INSTANCE``: a configured Odoo instance, read-only
  (``turbodoo.cli.instance``);
- ``turbodoo --version`` and ``turbodoo --help``.

Exit codes are stable (scripts may rely on them):

=====  ==========================================================
0      success
1      the command failed (for example: the TUI needs a terminal)
2      usage error (unknown command or option)
130    interrupted (Ctrl+C)
=====  ==========================================================

The TUI is imported only when it runs, so the other commands never load
Textual (tests/test_cli.py checks it).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from turboframe import web  # the web mode; it imports neither aiohttp nor Textual until it serves

from turbodoo import __version__
from turbodoo.core.about import about_lines
from turbodoo.cli import instance as instance_cli
from turbodoo.cli import workspace as workspace_cli
from turbodoo.i18n import _
from turbodoo.services.about import about

# The TUI's themes and colour depths, named here so that the CLI does not load Textual (turbodoo.tui.themes).
PALETTES = ["turbo-pascal", "turbo-c", "free-pascal", "modern-dark", "phosphor-white", "phosphor-green",
            "phosphor-green-black", "phosphor-amber", "phosphor-amber-black"]
DEPTHS = ["auto", "truecolor", "256", "16"]

COMMAND_NAMES = ("about", "addons", "instance", "models", "tui", "workspace")  # a folder with one of these names is opened with: turbodoo tui NAME

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="turbodoo",
        description=_("A keyboard-first terminal workbench for Odoo development and technical operations."),
        epilog=_("With no command, the terminal user interface starts; with --web [HOST:]PORT it is served to a "
                 "web browser on this machine (turbodoo tui --help). The manual: "
                 "https://github.com/divengine/turbodoo/wiki"),
    )
    parser.add_argument("--version", action="version", version=f"turbodoo {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    about_cmd = commands.add_parser("about", help=_("show what Turbodoo is and what it runs on"))
    about_cmd.add_argument("--json", action="store_true", help=_("print the result as JSON"))
    about_cmd.add_argument("--licenses", nargs="?", const="", default=None, metavar="DIR",
                           help=_("the licenses of what the standalone binary carries: listed, or copied into DIR"))
    addons_cmd = commands.add_parser("addons", help=_("list the Odoo addons in a folder (no server, nothing run)"))
    addons_cmd.add_argument("path", nargs="?", type=Path, default=Path("."),
                            help=_("a folder of addons, a repository, or one addon (default: here)"))
    addons_cmd.add_argument("--json", action="store_true", help=_("print the result as JSON"))
    addons_cmd.add_argument("--files", action="store_true", help=_("with --json: every file of each group"))
    models_cmd = commands.add_parser("models", help=_("list the Odoo models of a folder of addons (static, no server)"))
    models_cmd.add_argument("path", nargs="?", default=".",
                            help=_("a folder of addons, a repository, or one addon (default: here)"))
    models_cmd.add_argument("model", nargs="?", help=_("a model's technical name, such as sale.order"))
    models_cmd.add_argument("--json", action="store_true", help=_("print the result as JSON"))
    models_cmd.add_argument("--depth", type=int, choices=(1, 2), default=1, help=_("relations shown: 1 or 2 steps"))
    models_cmd.add_argument("--incoming", action="store_true", help=_("also the fields of other models pointing to it"))
    tui_cmd = commands.add_parser("tui", help=_("start the terminal user interface (the default)"))
    tui_cmd.add_argument("path", nargs="?", type=Path, help=_("a folder of Odoo addons (or a file) to open"))
    tui_cmd.add_argument("--workspace", type=Path, metavar="DIR",
                         help=_("the workspace (the folder with .turbodoo/settings.json; default: the one that "
                                "holds PATH)"))
    tui_cmd.add_argument("--palette", choices=PALETTES,
                         help=_("colour theme (default: the one chosen in Options > Colors, else turbo-pascal)"))
    tui_cmd.add_argument("--colors", choices=DEPTHS,
                         help=_("colour depth (default: what the terminal says it supports)"))
    python = tui_cmd.add_argument_group(_("Python and Odoo (for the language server; also Options > Python and Odoo)"))
    python.add_argument("--python", type=Path, metavar="PATH",
                        help=_("the Python interpreter, or its virtual environment (default: the folder's .venv)"))
    python.add_argument("--odoo", type=Path, metavar="DIR", help=_("the Odoo Community checkout (holds odoo/ and addons/)"))
    python.add_argument("--enterprise", type=Path, metavar="DIR", help=_("the Odoo Enterprise addons folder"))
    python.add_argument("--addons", type=Path, metavar="DIR", action="append", default=[],
                        help=_("a folder of custom addons (repeat it for more)"))
    # TurboFrame's web mode: main() hands these two to turboframe.web before this parser reads the rest
    served = tui_cmd.add_argument_group(_("In a web browser"))
    served.add_argument("--web", metavar="[HOST:]PORT", default=argparse.SUPPRESS,
                        help=_("serve Turbodoo to a web browser on this address of this machine (127.0.0.1:8000 "
                               "by default); open the address it prints. Each tab is its own Turbodoo"))
    served.add_argument("--res", metavar="COLSxROWS|auto", default=argparse.SUPPRESS,
                        help=_("with --web: the size of the screen in the browser, in characters (120x40), or "
                               "auto to follow the window (the default)"))
    workspace_cli.add_parser(commands)
    instance_cli.add_parser(commands)
    return parser


def run_licenses(target: str, out: TextIO, err: TextIO) -> int:
    """``turbodoo about --licenses [DIR]``: the binary's license texts (packaging/licenses.py), listed or copied."""
    import shutil

    from turbodoo.frozen import licenses_folder

    folder = licenses_folder()
    if folder is None:
        out.write(_("Turbodoo is installed as a Python package here: each package it uses carries its own license "
                    "files (pip show --files NAME). Turbodoo itself is GPL-3.0-or-later.") + "\n")
        return EXIT_OK
    if not target:
        out.write((folder / "README.txt").read_text(encoding="utf-8"))
        return EXIT_OK
    dest = Path(target).expanduser()
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        err.write(_("turbodoo: {path}: not an empty folder").format(path=dest) + "\n")
        return EXIT_FAILURE
    shutil.copytree(folder, dest, dirs_exist_ok=True)
    out.write(_("The license texts are in {path}").format(path=dest) + "\n")
    return EXIT_OK


def run_about(as_json: bool, out: TextIO) -> int:
    info = about()
    if as_json:
        out.write(json.dumps(info.to_dict(), ensure_ascii=False, indent=2) + "\n")
    else:
        out.write("\n".join(about_lines(info)) + "\n")
    return EXIT_OK


def run_addons(path: Path, as_json: bool, files: bool, out: TextIO, err: TextIO) -> int:
    from turbodoo.core.addons import Code, inventory_lines
    from turbodoo.services.addons import scan

    inventory = scan(path)
    if any(d.code is Code.NOT_FOUND for d in inventory.diagnostics):
        err.write(_("turbodoo: {path}: not a folder").format(path=path) + "\n")
        return EXIT_USAGE
    if as_json:
        out.write(json.dumps(inventory.to_dict(files=files), ensure_ascii=False, indent=2) + "\n")
    else:
        out.write("\n".join(inventory_lines(inventory)) + "\n")
    return EXIT_OK


def run_models(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    from turbodoo.core.models import index_lines, model_dict, model_lines
    from turbodoo.services.models import scan_models

    path, model = Path(args.path), args.model
    if model is None and not path.exists() and "." in args.path and "/" not in args.path:
        path, model = Path("."), args.path  # turbodoo models sale.order: here
    if not path.is_dir():
        err.write(_("turbodoo: {path}: not a folder").format(path=path) + "\n")
        return EXIT_USAGE
    index = scan_models(path).index
    if model is not None and index.get(model) is None:
        err.write(_("turbodoo: {model}: no such model in {path}").format(model=model, path=path) + "\n")
        return EXIT_FAILURE
    if args.json:
        data = (dict(model_dict(index, model), relations=index.neighbourhood(model, args.depth, args.incoming).to_dict())
                if model is not None else index.to_dict())
        out.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    else:
        lines = model_lines(index, model, args.depth, args.incoming) if model is not None else index_lines(index)
        out.write("\n".join(lines) + "\n")
    return EXIT_OK


def python_setup(args: argparse.Namespace):
    """The Python setup the options give (absolute paths), and what is wrong with it."""
    from turbodoo.services.lsp import PythonSetup  # not at module level: pygls is loaded only for the TUI

    def absolute(path: Path | None) -> Path | None:
        return path.expanduser().absolute() if path is not None else None

    setup = PythonSetup(absolute(getattr(args, "python", None)), absolute(getattr(args, "odoo", None)),
                        absolute(getattr(args, "enterprise", None)),
                        tuple(absolute(p) for p in getattr(args, "addons", None) or ()))
    return setup, setup.problems()


def run_tui(err: TextIO, path: Path | None = None, palette: str | None = None, colors: str | None = None,
            setup=None, workspace: Path | None = None) -> int:
    if path is not None and not path.exists():
        err.write(_("turbodoo: {path}: no such file or folder").format(path=path) + "\n")
        return EXIT_USAGE
    if workspace is not None and not (workspace / ".turbodoo" / "settings.json").is_file():
        err.write(_("turbodoo: {path}: no .turbodoo/settings.json there (turbodoo workspace init creates it)").format(
            path=workspace) + "\n")
        return EXIT_USAGE
    # a web session (TurboFrame's web mode) has no terminal: Textual draws through the page's
    if not os.environ.get(web.WEB_CHILD_ENV) and not (sys.stdin.isatty() and sys.stdout.isatty()):
        err.write(_("turbodoo: the terminal user interface needs an interactive terminal") + "\n")
        return EXIT_FAILURE
    from turbodoo.tui.app import run  # imported here: Textual is loaded only for the TUI

    return run(path or workspace, palette=palette, colors=colors, python=setup,
               workspace=workspace.expanduser().resolve() if workspace is not None else None)


def run_web(err: TextIO, argv: list[str], served: web.WebOptions, path: Path | None,
            workspace: Path | None) -> int:
    """Serve the TUI to a browser until Ctrl+C (``turboframe.web.launch``); each session is ``turbodoo ARGV``."""
    if path is not None and not path.exists():
        err.write(_("turbodoo: {path}: no such file or folder").format(path=path) + "\n")
        return EXIT_USAGE
    if workspace is not None and not (workspace / ".turbodoo" / "settings.json").is_file():
        err.write(_("turbodoo: {path}: no .turbodoo/settings.json there (turbodoo workspace init creates it)").format(
            path=workspace) + "\n")
        return EXIT_USAGE
    where = f"--web={served.url_host}:{served.port}"
    res = [f"--res={served.res[0]}x{served.res[1]}"] if served.res else []
    try:
        web.launch(["turbodoo", where, *res, *argv], title="Turbodoo")
    except SystemExit as stop:  # the web extra missing, the port taken: TurboFrame said why
        return int(stop.code) if isinstance(stop.code, int) else EXIT_USAGE
    return EXIT_OK


def main(argv: Sequence[str] | None = None, *, out: TextIO | None = None, err: TextIO | None = None) -> int:
    """Run one command and return its exit code (argparse's own exits are turned into codes)."""
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in COMMAND_NAMES and argv[0] not in ("-h", "--help", "--version") and (
            argv[0].startswith("-") or Path(argv[0]).exists()):
        argv.insert(0, "tui")  # turbodoo PATH, turbodoo --python PY PATH: the TUI's options without its name
    served = None
    if any(a in ("--web", "--res") or a.startswith(("--web=", "--res=")) for a in argv):
        try:
            served, rest = web.split_web_args(argv)
        except web.WebUsageError as exc:
            err.write(f"turbodoo: {exc}\n")
            return EXIT_USAGE
        if served is None or not rest or rest[0] != "tui":
            err.write(_("turbodoo: --web serves the terminal user interface; it does not go with a command") + "\n")
            return EXIT_USAGE
        argv = rest  # read and checked here, so a mistake is said once and not in every tab
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:  # --help, --version (0) and usage errors (2)
        return int(stop.code) if isinstance(stop.code, int) else EXIT_USAGE
    try:
        if args.command == "about":
            if args.licenses is not None:
                return run_licenses(args.licenses, out, err)
            return run_about(args.json, out)
        if args.command == "addons":
            return run_addons(args.path, args.json, args.files, out, err)
        if args.command == "models":
            return run_models(args, out, err)
        if args.command == "workspace":
            return workspace_cli.run(args, out, err)
        if args.command == "instance":
            return instance_cli.run(args, out, err)
        setup, problems = python_setup(args)
        if problems:
            for problem in problems:
                err.write(f"turbodoo: {problem}\n")
            return EXIT_USAGE
        if served is not None:
            return run_web(err, argv, served, getattr(args, "path", None), getattr(args, "workspace", None))
        return run_tui(err, getattr(args, "path", None), getattr(args, "palette", None), getattr(args, "colors", None),
                       setup=setup, workspace=getattr(args, "workspace", None))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED


def entry_point() -> None:
    """The ``turbodoo`` console script."""
    sys.exit(main())
