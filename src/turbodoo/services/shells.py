# SPDX-License-Identifier: GPL-3.0-or-later
"""Routes through an Odoo shell: ``odoo_shell`` on this machine, ``docker_exec`` in a container, ``ssh`` on
another machine (#12). Read-only, non-interactive, bounded in time.

Each adapter starts ``odoo-bin shell -d <the instance's database>`` (with ``-c`` when the route names a
configuration file) as an **argument list**, never through a local shell:

========================  ============================================================================
``odoo_shell``            ``[python] odoo_bin shell -d DB [-c CONFIG] --log-level=warn``, paths relative
                          to the workspace
``docker_exec``           ``docker exec -i CONTAINER ...`` or ``docker compose -f FILE exec -T SERVICE ...``
``ssh``                   ``ssh -o BatchMode=yes -o ConnectTimeout=10 -T [-p PORT] [-l USER] -- HOST CMD``
========================  ============================================================================

ssh hands its command to the remote shell as one line: every word of it is quoted (``shlex.join``), and
the host and the user are names (``core.instances`` refuses anything that could be an option).

What runs in the shell is Turbodoo's own fixed script, given on the standard input, which then ends: Odoo's
shell reads a script from a standard input that is not a terminal, runs it, rolls the transaction back
and exits. No terminal is attached, so nothing can ask for anything (ssh's ``BatchMode`` turns its
prompts off, ``docker exec`` gets no ``-t``); a route that would need an answer fails instead. The
script prints one line, ``@@TURBODOO@@`` and JSON: the version (``odoo.release``), the database
(``env.cr.dbname``) and the user (``env.uid``, the superuser in a shell: U7), or a page of modules. It
reads; it never writes or commits.

**With a terminal** (``argv(target, terminal=True)``: Instances > Odoo shell, only on a route whose settings say
``interactive``, docs/architecture/console.md, 3): the same argument list without ``--log-level``, with ``docker
exec -it``, ``docker compose exec`` without ``-T`` and ``ssh -t``. The user types in Odoo's shell; when it ends, the
session ends: nothing runs behind it. ``terminal_environment`` keeps prompts and pagers.

The program gets Turbodoo's environment without the credential variables the settings or the command name
(``Target.hidden_variables``), no secret in its arguments (shell routes have none: provider ``system``),
dies with Turbodoo (``turboframe.process``) and is killed after the route's timeout. It never
blocks the interface: everything is ``asyncio``.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path

from turboframe import process as children

from turbodoo.core.capabilities import Evidence, EvidenceKind, ServerIdentity
from turbodoo.core.instances import RouteKind
from turbodoo.core.problems import ErrorCode
from turbodoo.core.versions import parse_version
from turbodoo.services.routes import Adapter, Page, Probe, Target, fail, now

MARKER = "@@TURBODOO@@"
MAX_OUTPUT = 4 << 20  # more than this from a shell is refused
MODULE_FIELDS = ["name", "shortdesc", "state", "latest_version", "author", "application"]

PROBE_SCRIPT = f"""\
import json as _turbodoo_json
import odoo.release as _turbodoo_release
print({MARKER!r} + _turbodoo_json.dumps({{
    "version_info": list(_turbodoo_release.version_info[:2]), "version": _turbodoo_release.version,
    "database": env.cr.dbname, "user_id": env.uid}}))
env.cr.rollback()
"""

MODULES_SCRIPT = """\
import json as _turbodoo_json
_turbodoo_model = env["ir.module.module"]
print({marker!r} + _turbodoo_json.dumps({{
    "total": _turbodoo_model.search_count([]),
    "rows": _turbodoo_model.search_read([], {fields!r}, offset={offset:d}, limit={limit:d}, order="name")}},
    default=str))
env.cr.rollback()
"""


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    line = lines[-1] if lines else ""
    return line if len(line) <= 300 else line[:297] + "..."


class ShellAdapter(Adapter):
    """The common part: run the shell with a script, read the marked answer, classify what went wrong."""

    program = "odoo-bin"

    def argv(self, target: Target, *, terminal: bool = False) -> list[str]:
        """The program and its arguments: for a probe, or with ``terminal`` for the user on a terminal."""
        raise NotImplementedError

    def shell_args(self, target: Target, *, terminal: bool = False) -> list[str]:
        """``shell -d DB [-c CONFIG]``: the database is the instance's, never chosen here. A probe's output is
        quiet (``--log-level=warn``); a terminal's shows what Odoo says."""
        args = ["shell", "-d", target.instance.database or ""]
        if target.route.config:
            args += ["-c", self.path(target, target.route.config)]
        return args if terminal else args + ["--log-level=warn"]

    def path(self, target: Target, value: str) -> str:
        return value

    def environment(self, target: Target) -> dict[str, str]:
        """Turbodoo's environment without the route's credential variables, with prompts and pagers off."""
        return children.quiet_env(self.terminal_environment(target))

    def terminal_environment(self, target: Target) -> dict[str, str]:
        """Turbodoo's environment without the route's credential variables: for a terminal, prompts and pagers
        stay."""
        return {k: v for k, v in os.environ.items() if k not in target.hidden_variables}

    def failure(self, target: Target, code: int, stderr: str):
        """The exit code and the last line of stderr, as a problem of this route."""
        line = _last_line(stderr)
        return fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"{self.program} ended with exit code {code}"
                    + (f": {line}" if line else ""), ref=f"{self.program} exit {code}")

    async def run(self, target: Target, script: str) -> dict:
        if not target.instance.database:
            raise fail(target, ErrorCode.UNSUPPORTED, "a shell route needs the instance's database")
        argv = self.argv(target)
        try:  # a session of its own: on a timeout whatever it started goes with it (killed and reaped)
            done = await children.communicate(*argv, input=script.encode(), timeout=target.timeout, group=True,
                                              env=self.environment(target),
                                              cwd=str(target.root) if target.root else None)
        except OSError as error:
            raise fail(target, ErrorCode.NETWORK, f"{argv[0]} did not start ({error.strerror or error})",
                       ref=f"{self.program} not started") from None
        if done.timed_out:
            raise fail(target, ErrorCode.NETWORK, f"{self.program} gave no answer within {target.timeout:g} seconds",
                       ref=f"{self.program} timeout")
        out, stdout, stderr = done.out, done.text("out"), done.text("err")
        if len(out) > MAX_OUTPUT:
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"{self.program} printed more than "
                       f"{MAX_OUTPUT >> 20} MiB", ref=f"{self.program} output")
        answers = [line[len(MARKER):] for line in stdout.splitlines() if line.startswith(MARKER)]
        if done.code != 0 or not answers:
            if done.code == 0:
                raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"{self.program} ran, but the Odoo shell did not "
                           "answer: is it an odoo-bin, with the database?", ref=f"{self.program} no answer")
            raise self.failure(target, done.code, stderr)
        try:
            answer = json.loads(answers[-1])
        except ValueError:
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, "the Odoo shell's answer is not JSON",
                       ref=f"{self.program} answer") from None
        if not isinstance(answer, dict):
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, "the Odoo shell's answer is not an object",
                       ref=f"{self.program} answer")
        return answer

    async def probe(self, target: Target) -> Probe:
        answer = await self.run(target, PROBE_SCRIPT)
        version = parse_version(answer)
        user_id = answer.get("user_id")
        if not version.ok or not isinstance(user_id, int):
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, "the Odoo shell did not say its version and user",
                       ref=f"{self.program} answer")
        database = answer.get("database") if isinstance(answer.get("database"), str) else None
        shown = version.value.reported or version.value.series
        seen = Evidence(EvidenceKind.PROBED, f"odoo.release in the shell: Odoo {shown}", f"{self.program} shell",
                        now())
        opened = Evidence(EvidenceKind.PROBED, f"a shell opened database {database} as user {user_id}",
                          f"{self.program} shell", now())
        return Probe(ServerIdentity(version.value, database, user_id), (seen, opened))

    async def modules(self, target: Target, offset: int, limit: int) -> Page:
        script = MODULES_SCRIPT.format(marker=MARKER, fields=MODULE_FIELDS, offset=int(offset), limit=int(limit))
        answer = await self.run(target, script)
        rows, total = answer.get("rows"), answer.get("total")
        if not isinstance(rows, list) or not isinstance(total, int):
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, "the Odoo shell did not list the modules",
                       model="ir.module.module", method="search_read")
        items = tuple({k: row.get(k) for k in MODULE_FIELDS} for row in rows if isinstance(row, dict))
        return Page(items, offset, limit, total)


class OdooShellAdapter(ShellAdapter):
    """``odoo-bin shell`` on this machine: the route's ``odoo_bin``, run by its ``python`` when it names one."""

    kind = RouteKind.ODOO_SHELL

    def path(self, target: Target, value: str) -> str:
        path = Path(value)
        if not path.is_absolute() and target.root is not None:
            path = target.root / path
        return str(path)

    def argv(self, target: Target, *, terminal: bool = False) -> list[str]:
        route = target.route
        program = [self.path(target, route.python)] if route.python else []
        return [*program, self.path(target, route.odoo_bin or "odoo-bin"), *self.shell_args(target, terminal=terminal)]


class DockerAdapter(ShellAdapter):
    """``odoo shell`` in a container: ``docker exec -i`` or ``docker compose exec -T`` for a probe, with a terminal
    (``-it``, no ``-T``) only for Instances > Odoo shell."""

    kind = RouteKind.DOCKER_EXEC
    program = "docker"

    def argv(self, target: Target, *, terminal: bool = False) -> list[str]:
        route = target.route
        shell = [route.odoo_bin or "odoo", *self.shell_args(target, terminal=terminal)]  # paths inside, as written
        if route.container:
            return ["docker", "exec", "-it" if terminal else "-i", route.container, *shell]
        compose = Path(route.compose_file or "docker-compose.yml")
        if not compose.is_absolute() and target.root is not None:
            compose = target.root / compose
        return ["docker", "compose", "-f", str(compose), "exec", *([] if terminal else ["-T"]),
                route.service or "odoo", *shell]

    def failure(self, target: Target, code: int, stderr: str):
        line = _last_line(stderr)
        if "permission denied" in stderr.lower() and "docker" in stderr.lower():
            return fail(target, ErrorCode.ACCESS_DENIED, f"docker refused this user: {line}", ref="docker denied",
                        capability="odoo.shell")
        if "cannot connect to the docker daemon" in stderr.lower():
            return fail(target, ErrorCode.NETWORK, f"docker is not running here: {line}", ref="docker daemon")
        return super().failure(target, code, stderr)


class SshAdapter(ShellAdapter):
    """``odoo-bin shell`` on another machine through the user's own ssh: agent and configuration, no prompt."""

    kind = RouteKind.SSH
    program = "ssh"

    def argv(self, target: Target, *, terminal: bool = False) -> list[str]:
        route = target.route
        argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-t" if terminal else "-T"]
        if route.port:
            argv += ["-p", str(route.port)]
        if route.user:
            argv += ["-l", route.user]
        remote = shlex.join([route.odoo_bin or "odoo-bin", *self.shell_args(target, terminal=terminal)])
        return [*argv, "--", route.host or "", remote]

    def failure(self, target: Target, code: int, stderr: str):
        line = _last_line(stderr)
        if code == 255 and "permission denied" in stderr.lower():
            return fail(target, ErrorCode.AUTHENTICATION, f"ssh was refused: {line} (Turbodoo never asks for a "
                        "password: use your ssh agent or key)", ref="ssh 255")
        if code == 255:
            return fail(target, ErrorCode.NETWORK, f"ssh could not reach {target.route.host}: {line}", ref="ssh 255")
        return super().failure(target, code, stderr)
