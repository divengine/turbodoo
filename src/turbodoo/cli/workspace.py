# SPDX-License-Identifier: GPL-3.0-or-later
"""``turbodoo workspace show|init|trust [DIR]``: a workspace's settings, from the command line (#10).

- ``show [DIR] [--json]``: the workspace that holds ``DIR`` (the current folder by default: it is the
  folder this command names, never assumed by any other command), its sources and instances, the global
  instances, and where each one is defined.
- ``init [DIR] [--name NAME]``: create ``DIR/.turbodoo/settings.json``, never over an existing one.
- ``trust [DIR]``: add the workspace to the trusted ones of the global settings, so that its routes that
  run programs (``odoo_shell``, ``docker_exec``, ``ssh``) may run.

Problems go to stderr with their stable code, and in ``--json`` output under ``problems``; the exit code
is then 1.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable
from pathlib import Path
from typing import TextIO

from turbodoo.core.problems import Problem
from turbodoo.i18n import _
from turbodoo.services import settings as store

EXIT_OK, EXIT_FAILURE = 0, 1


def add_parser(commands) -> None:
    workspace = commands.add_parser("workspace", help=_("show, create or trust a workspace's settings"))
    actions = workspace.add_subparsers(dest="workspace_command", metavar="ACTION", required=True)
    show = actions.add_parser("show", help=_("the workspace at or above DIR, its sources and instances"))
    show.add_argument("dir", nargs="?", type=Path, help=_("a folder in the workspace (default: the current one)"))
    show.add_argument("--json", action="store_true", help=_("print the result as JSON"))
    init = actions.add_parser("init", help=_("create DIR/.turbodoo/settings.json"))
    init.add_argument("dir", nargs="?", type=Path, help=_("the workspace folder (default: the current one)"))
    init.add_argument("--name", help=_("the workspace's name (default: the folder's)"))
    trust = actions.add_parser("trust", help=_("let the workspace's shell, docker and ssh routes run programs"))
    trust.add_argument("dir", nargs="?", type=Path, help=_("a folder in the workspace (default: the current one)"))


def report_problems(problems: Iterable[Problem], err: TextIO) -> None:
    for problem in problems:
        err.write(f"turbodoo: {problem.code.value}: {problem.message}\n")


def run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    folder = (args.dir or Path.cwd()).expanduser()
    if args.workspace_command == "init":
        try:
            settings = store.init_workspace(folder, args.name)
        except store.SettingsError as exc:
            report_problems(exc.problems, err)
            return EXIT_FAILURE
        out.write(_("Created {path}: workspace {name}, {count} source folders.").format(
            path=store.workspace_file(folder.resolve()), name=settings.name, count=len(settings.sources)) + "\n")
        return EXIT_OK
    root = store.find_workspace(folder)
    if args.workspace_command == "trust":
        if root is None:
            err.write("turbodoo: " + _("{path}: no workspace at or above it").format(path=folder) + "\n")
            return EXIT_FAILURE
        try:
            store.trust(root)
        except store.SettingsError as exc:
            report_problems(exc.problems, err)
            return EXIT_FAILURE
        out.write(_("Trusted {path}: its shell, docker and ssh routes may run.").format(path=root) + "\n")
        return EXIT_OK
    opened = store.open_run(root)
    if not opened.ok:
        if args.json:
            out.write(json.dumps({"problems": [p.to_dict() for p in opened.problems]}, indent=2) + "\n")
        report_problems(opened.problems, err)
        return EXIT_FAILURE
    info = store.describe(opened.value)
    if args.json:
        out.write(json.dumps(info, ensure_ascii=False, indent=2) + "\n")
    else:
        out.write("\n".join(store.summary_lines(info)) + "\n")
    return EXIT_OK
