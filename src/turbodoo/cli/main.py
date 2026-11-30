# SPDX-License-Identifier: GPL-3.0-or-later
"""``turbodoo``: the command line.

Commands:

- ``turbodoo [PATH]`` or ``turbodoo tui [PATH]``: the terminal user interface, with the folder (or the
  file, in its folder) ``PATH`` open;
- ``turbodoo about [--json]``: what Turbodoo is and what it runs on;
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
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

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

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130
COMMAND_NAMES = ("about", "tui", "workspace", "instance")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="turbodoo",
        description=_("A keyboard-first terminal workbench for Odoo development and technical operations."),
        epilog=_("With no command, the terminal user interface starts."),
    )
    parser.add_argument("--version", action="version", version=f"turbodoo {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    about_cmd = commands.add_parser("about", help=_("show what Turbodoo is and what it runs on"))
    about_cmd.add_argument("--json", action="store_true", help=_("print the result as JSON"))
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
    workspace_cli.add_parser(commands)
    instance_cli.add_parser(commands)
    return parser


def run_about(as_json: bool, out: TextIO) -> int:
    info = about()
    if as_json:
        out.write(json.dumps(info.to_dict(), ensure_ascii=False, indent=2) + "\n")
    else:
        out.write("\n".join(about_lines(info)) + "\n")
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
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        err.write(_("turbodoo: the terminal user interface needs an interactive terminal") + "\n")
        return EXIT_FAILURE
    from turbodoo.tui.app import run  # imported here: Textual is loaded only for the TUI

    return run(path or workspace, palette=palette, colors=colors, python=setup,
               workspace=workspace.expanduser().resolve() if workspace is not None else None)


def main(argv: Sequence[str] | None = None, *, out: TextIO | None = None, err: TextIO | None = None) -> int:
    """Run one command and return its exit code (argparse's own exits are turned into codes)."""
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not argv[0].startswith("-") and argv[0] not in COMMAND_NAMES and Path(argv[0]).exists():
        argv.insert(0, "tui")  # turbodoo PATH: the TUI on that folder
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:  # --help, --version (0) and usage errors (2)
        return int(stop.code) if isinstance(stop.code, int) else EXIT_USAGE
    try:
        if args.command == "about":
            return run_about(args.json, out)
        if args.command == "workspace":
            return workspace_cli.run(args, out, err)
        if args.command == "instance":
            return instance_cli.run(args, out, err)
        setup, problems = python_setup(args)
        if problems:
            for problem in problems:
                err.write(f"turbodoo: {problem}\n")
            return EXIT_USAGE
        return run_tui(err, getattr(args, "path", None), getattr(args, "palette", None), getattr(args, "colors", None),
                       setup=setup, workspace=getattr(args, "workspace", None))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED


def entry_point() -> None:
    """The ``turbodoo`` console script."""
    sys.exit(main())
