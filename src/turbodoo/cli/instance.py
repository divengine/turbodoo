# SPDX-License-Identifier: GPL-3.0-or-later
"""``turbodoo instance info|models|fields|modules INSTANCE``: a configured Odoo instance, read-only (#6, #12).

- ``info INSTANCE``: probe every route (or ``--route R``): the server's version, the database, the user
  each route acts as, its capabilities, and whether the routes agree. Exit 0 when a route identified the
  instance (the report is the result), 1 when none could.
- ``models INSTANCE``, ``modules INSTANCE``, ``fields INSTANCE MODEL``: one page (``--offset``,
  ``--limit``, at most 500 rows) through the first route that can, or ``--route R``. A refusal never
  moves to another route.

The instances come from the global settings and, with ``--workspace DIR``, from that workspace (the one
that holds ``DIR``). Nothing assumes the current directory is a workspace. Credentials follow each route's
provider; ``--credential-env VAR`` reads an HTTP route's secret from ``VAR`` for this command only. A
``session`` route asks for its secret without echo when the command runs in a terminal, and is refused
in automation. No secret is ever printed.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import sys
from pathlib import Path
from typing import TextIO

from turbodoo.cli.workspace import report_problems
from turbodoo.core.instances import InstanceDef, RouteDef
from turbodoo.i18n import _
from turbodoo.services import settings as store
from turbodoo.services.credentials import Secrets
from turbodoo.services.instances import Inspector, Listing, info_lines

EXIT_OK, EXIT_FAILURE = 0, 1


def add_parser(commands) -> None:
    instance = commands.add_parser("instance", help=_("inspect a configured Odoo instance, read-only"))
    actions = instance.add_subparsers(dest="instance_command", metavar="ACTION", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--route", help=_("the route to use (default: every route for info, else the first "
                                          "one that can)"))
    common.add_argument("--workspace", type=Path, metavar="DIR",
                        help=_("the workspace that holds DIR (default: none, the global settings only)"))
    common.add_argument("--credential-env", metavar="VAR",
                        help=_("read an HTTP route's secret from this environment variable, for this command"))
    common.add_argument("--timeout", type=float, default=30.0, help=_("seconds per request (default: 30)"))
    common.add_argument("--json", action="store_true", help=_("print the result as JSON"))
    paged = argparse.ArgumentParser(add_help=False)
    paged.add_argument("--offset", type=int, default=0, help=_("the first row (default: 0)"))
    paged.add_argument("--limit", type=int, default=100, help=_("how many rows, at most 500 (default: 100)"))
    info = actions.add_parser("info", parents=[common], help=_("version, database and user of every route"))
    info.add_argument("instance", metavar="INSTANCE")
    models = actions.add_parser("models", parents=[common, paged], help=_("the models (ir.model)"))
    models.add_argument("instance", metavar="INSTANCE")
    fields = actions.add_parser("fields", parents=[common, paged], help=_("a model's fields (fields_get)"))
    fields.add_argument("instance", metavar="INSTANCE")
    fields.add_argument("model", metavar="MODEL")
    modules = actions.add_parser("modules", parents=[common, paged], help=_("the modules (ir.module.module)"))
    modules.add_argument("instance", metavar="INSTANCE")


def _interactive() -> bool:
    try:
        return sys.stdin.isatty() and sys.stderr.isatty()
    except (AttributeError, ValueError):
        return False


async def _ask(instance: InstanceDef, route: RouteDef) -> str | None:
    prompt = _("Secret for {instance}/{route} ({endpoint}, database {database}, account {account}): ").format(
        instance=instance.name, route=route.name, endpoint=route.endpoint, database=instance.database or "-",
        account=route.credential.account or "-")
    try:
        return await asyncio.to_thread(getpass.getpass, prompt)
    except (EOFError, KeyboardInterrupt):
        return None


def _columns(listing: Listing, keys: list[str]) -> list[str]:
    rows = [[("" if row.get(k) in (None, False) else ("yes" if row.get(k) is True else str(row.get(k))))
             for k in keys] for row in listing.page.items]
    widths = [max([len(k)] + [len(r[i]) for r in rows]) for i, k in enumerate(keys)]
    lines = ["  ".join(k.ljust(w) for k, w in zip(keys, widths)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows]
    page = listing.page
    end = page.offset + len(page.items)
    total = f" of {page.total}" if page.total is not None else ""
    lines.append(_("rows {first}-{last}{total} through route {route} (as user {user}, {support})").format(
        first=page.offset + 1 if page.items else 0, last=end, total=total, route=listing.route,
        user=listing.user_id if listing.user_id is not None else "?",
        support=listing.gate.support.value if listing.gate.support else "?"))
    if page.next_offset is not None:
        lines.append(_("more: --offset {offset}").format(offset=page.next_offset))
    return lines


COLUMNS = {"models": ["model", "name", "state", "transient"],
           "modules": ["name", "state", "latest_version", "shortdesc"],
           "fields": ["name", "type", "relation", "string", "required", "store"]}


async def _run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = None
    if args.workspace is not None:
        root = store.find_workspace(args.workspace)
        if root is None:
            err.write("turbodoo: " + _("{path}: no workspace at or above it").format(path=args.workspace) + "\n")
            return EXIT_FAILURE
    opened = store.open_run(root)
    if not opened.ok:
        report_problems(opened.problems, err)
        return EXIT_FAILURE
    interactive = _interactive()
    inspector = Inspector(opened.value, Secrets(), ask=_ask if interactive else None, interactive=interactive,
                          env_override=args.credential_env, timeout=args.timeout)
    command = args.instance_command
    if command == "info":
        outcome = await inspector.info(args.instance, args.route)
        if outcome.ok:
            info = outcome.value
            out.write(json.dumps(info.to_dict(), ensure_ascii=False, indent=2) + "\n" if args.json
                      else "\n".join(info_lines(info)) + "\n")
            problems = [r.problem for r in info.routes if r.problem is not None]
            if not info.identified:
                report_problems(problems or [], err)
                return EXIT_FAILURE
            return EXIT_OK
    elif command == "fields":
        outcome = await inspector.fields(args.instance, args.model, args.route, args.offset, args.limit)
    else:
        call = inspector.models if command == "models" else inspector.modules
        outcome = await call(args.instance, args.route, args.offset, args.limit)
    if not outcome.ok:
        if args.json:
            out.write(json.dumps({"problems": [p.to_dict() for p in outcome.problems]}, indent=2) + "\n")
        report_problems(outcome.problems, err)
        return EXIT_FAILURE
    if args.json:
        out.write(json.dumps(outcome.value.to_dict(), ensure_ascii=False, indent=2) + "\n")
    else:
        out.write("\n".join(_columns(outcome.value, COLUMNS[command])) + "\n")
    return EXIT_OK


def run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    return asyncio.run(_run(args, out, err))
