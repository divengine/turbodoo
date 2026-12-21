# SPDX-License-Identifier: GPL-3.0-or-later
"""Shell routes (#12): odoo_shell, docker_exec and ssh with fake executables on PATH. The fake odoo-bin
plays Odoo's shell (it runs the script it reads with an ``env`` of its own); the fake docker and ssh record
how they were called and run it. No Odoo, no container, no network."""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from turbodoo.core.instances import RouteKind, parse_instance
from turbodoo.core.problems import ErrorCode
from turbodoo.core.workspace import SettingsScope
from turbodoo.services import settings as store
from turbodoo.services.credentials import Secrets
from turbodoo.services.instances import Inspector
from turbodoo.services.shells import DockerAdapter, OdooShellAdapter, SshAdapter

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fakes are POSIX scripts")

FAKE_ODOO = f"""#!{sys.executable}
# A stand-in for odoo-bin shell: records its call, then runs the script from stdin with a fake env.
import json, os, sys, time, types
log = os.environ["FAKE_LOG"]
with open(log, "a") as handle:
    handle.write(json.dumps({{"argv": sys.argv, "env": sorted(os.environ), "tty": os.isatty(0)}}) + "\\n")
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
if os.environ.get("FAKE_FAIL"):
    print("psycopg2.OperationalError: database " + os.environ["FAKE_FAIL"] + " does not exist", file=sys.stderr)
    sys.exit(1)
args = sys.argv[1:]
assert args[0] == "shell", args
database = args[args.index("-d") + 1]
release = types.ModuleType("odoo.release")
release.version_info = (int(os.environ.get("FAKE_MAJOR", "19")), 0, 0, "final", 0, "")
release.version = os.environ.get("FAKE_MAJOR", "19") + ".0"
odoo = types.ModuleType("odoo")
odoo.release = release
sys.modules.update({{"odoo": odoo, "odoo.release": release}})
MODULES = [{{"name": n, "shortdesc": n.title(), "state": "installed", "latest_version": "19.0.1.0",
            "author": "Odoo S.A.", "application": False}} for n in ("base", "mail", "web")]
class Model:
    def search_count(self, domain):
        return len(MODULES)
    def search_read(self, domain, fields, offset=0, limit=None, order=None):
        return [{{k: m[k] for k in ["id", *fields] if k in m}} for m in MODULES[offset:offset + limit]]
class Cursor:
    dbname = os.environ.get("FAKE_DB", database)
    def rollback(self):
        pass
    def commit(self):
        raise AssertionError("a read-only script never commits")
class Env:
    cr = Cursor()
    uid = 1
    def __getitem__(self, name):
        assert name == "ir.module.module", name
        return Model()
exec(sys.stdin.read(), {{"env": Env()}})
"""

FAKE_DOCKER = f"""#!{sys.executable}
import json, os, subprocess, sys
with open(os.environ["FAKE_LOG"], "a") as handle:
    handle.write(json.dumps({{"docker": sys.argv[1:]}}) + "\\n")
if os.environ.get("FAKE_DOCKER_DENIED"):
    print("permission denied while trying to connect to the Docker daemon socket", file=sys.stderr)
    sys.exit(1)
args = sys.argv[1:]
rest = args[3:] if args[0] == "exec" else args[args.index("exec") + 3:]   # after -i NAME / -T SERVICE
sys.exit(subprocess.run([os.environ["FAKE_ODOO"], *rest[1:]]).returncode)
"""

FAKE_SSH = f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as handle:
    handle.write(json.dumps({{"ssh": args}}) + "\\n")
if os.environ.get("FAKE_SSH_DENIED"):
    print("odoo@staging: Permission denied (publickey).", file=sys.stderr)
    sys.exit(255)
remote = args[args.index("--") + 2]
words = __import__("shlex").split(remote)
sys.exit(subprocess.run([os.environ["FAKE_ODOO"], *words[1:]]).returncode)
"""


@pytest.fixture
def fakes(tmp_path: Path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("odoo-bin", FAKE_ODOO), ("docker", FAKE_DOCKER), ("ssh", FAKE_SSH)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_ODOO", str(bin_dir / "odoo-bin"))
    monkeypatch.setenv("ACME_API_KEY", "s3cr3t-in-the-environment")  # a credential variable of the settings

    def calls() -> list[dict]:
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return bin_dir, calls


ROUTES = {
    "local": {"name": "local", "kind": "odoo_shell", "odoo_bin": "bin/odoo-bin", "config": "odoo.conf"},
    "box": {"name": "box", "kind": "docker_exec", "container": "acme-odoo-1", "config": "/etc/odoo/odoo.conf"},
    "compose": {"name": "compose", "kind": "docker_exec", "compose_file": "docker-compose.yml", "service": "odoo"},
    "ssh": {"name": "ssh", "kind": "ssh", "host": "staging.example.com", "user": "odoo", "port": 2222,
            "odoo_bin": "/opt/odoo dir/odoo-bin"},
}


def inspector(tmp_path: Path, routes: list[dict], *, trusted: bool = True, timeout: float = 20.0) -> Inspector:
    root = tmp_path
    (root / ".turbodoo").mkdir(exist_ok=True)
    api = {"name": "api", "kind": "json2", "url": "https://erp.example.com",
           "credential": {"provider": "env", "variable": "ACME_API_KEY"}}
    data = {"schema": 1, "instances": {"dev": {"database": "acme_dev", "routes": [*routes, api]}}}
    (root / ".turbodoo" / "settings.json").write_text(json.dumps(data))
    if trusted:
        store.trust(root)
    return Inspector(store.open_run(root).value, Secrets(), interactive=False, timeout=timeout)


# ---------------------------------------------------------------- the commands, as argument lists
def test_each_route_builds_an_argument_list_with_the_instances_database(tmp_path: Path):
    from turbodoo.services.routes import Target

    instance = parse_instance("dev", {"database": "acme_dev", "routes": list(ROUTES.values())}).value
    local, box, compose, ssh = instance.routes
    assert OdooShellAdapter().argv(Target(instance, local, tmp_path)) == [
        str(tmp_path / "bin/odoo-bin"), "shell", "-d", "acme_dev", "-c", str(tmp_path / "odoo.conf"), "--log-level=warn"]
    assert DockerAdapter().argv(Target(instance, box, tmp_path)) == [
        "docker", "exec", "-i", "acme-odoo-1", "odoo", "shell", "-d", "acme_dev", "-c", "/etc/odoo/odoo.conf",
        "--log-level=warn"]
    assert DockerAdapter().argv(Target(instance, compose, tmp_path))[:7] == [
        "docker", "compose", "-f", str(tmp_path / "docker-compose.yml"), "exec", "-T", "odoo"]
    argv = SshAdapter().argv(Target(instance, ssh, tmp_path))
    assert argv[:10] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-T", "-p", "2222", "-l", "odoo"]
    assert argv[10:12] == ["--", "staging.example.com"]
    assert shlex.split(argv[12]) == ["/opt/odoo dir/odoo-bin", "shell", "-d", "acme_dev", "--log-level=warn"]


@pytest.mark.parametrize("host", ["-oProxyCommand=touch /tmp/x", "staging example", "a;b"])
def test_an_ssh_host_that_could_be_an_option_or_a_command_is_refused(host: str):
    outcome = parse_instance("dev", {"database": "d", "routes": [{**ROUTES["ssh"], "host": host}]})
    assert not outcome.ok and "name or an address" in outcome.problems[0].message


# ---------------------------------------------------------------- running them
async def test_odoo_shell_probes_and_lists_modules_read_only(tmp_path: Path, fakes):
    bin_dir, calls = fakes
    found = inspector(tmp_path, [ROUTES["local"]])
    info = (await found.info("dev", "local")).value
    report = info.routes[0]
    assert report.problem is None and report.adapter == "available"
    assert report.report.identity.database == "acme_dev" and report.report.identity.user_id == 1
    assert report.report.identity.version.series == "19.0"
    call = calls()[0]
    assert call["argv"][1:] == ["shell", "-d", "acme_dev", "-c", str(tmp_path / "odoo.conf"), "--log-level=warn"]
    assert not call["tty"] and "ACME_API_KEY" not in call["env"]  # no terminal, no credential variable
    assert {"GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE", "GIT_PAGER", "PAGER"} <= set(call["env"])  # quiet_env
    modules = (await found.modules("dev", route="local", limit=2)).value
    assert [m["name"] for m in modules.page.items] == ["base", "mail"] and modules.page.total == 3
    assert modules.user_id == 1 and modules.page.next_offset == 2


async def test_docker_and_ssh_reach_the_same_shell(tmp_path: Path, fakes):
    _bin, calls = fakes
    found = inspector(tmp_path, [ROUTES["box"], ROUTES["compose"], ROUTES["ssh"]])
    info = (await found.info("dev")).value
    by_name = {r.route.name: r for r in info.routes}
    for name in ("box", "compose", "ssh"):
        assert by_name[name].problem is None, (name, by_name[name].problem)
    assert info.mismatch is None
    ssh = next(c["ssh"] for c in calls() if "ssh" in c)
    assert "BatchMode=yes" in ssh and "-T" in ssh
    assert all("s3cr3t" not in json.dumps(c) for c in calls())  # nothing secret in any argument


async def test_a_workspace_nobody_trusted_runs_nothing(tmp_path: Path, fakes):
    _bin, calls = fakes
    found = inspector(tmp_path, [ROUTES["box"], ROUTES["ssh"]], trusted=False)
    info = (await found.info("dev")).value
    assert {r.problem.code for r in info.routes if r.route.kind is not RouteKind.JSON2} == {ErrorCode.NOT_TRUSTED}
    assert (await found.modules("dev", route="box")).problems[0].code is ErrorCode.NOT_TRUSTED
    assert calls() == []


@pytest.mark.parametrize("variable, code, words", [
    ("FAKE_SSH_DENIED", ErrorCode.AUTHENTICATION, "never asks for a password"),
    ("FAKE_FAIL", ErrorCode.UNEXPECTED_RESPONSE, "acme_dev does not exist"),
    ("FAKE_DOCKER_DENIED", ErrorCode.ACCESS_DENIED, "docker refused"),
])
async def test_failures_are_classified_per_route(tmp_path: Path, fakes, monkeypatch, variable, code, words):
    monkeypatch.setenv(variable, "acme_dev")
    route = ROUTES["box"] if "DOCKER" in variable else ROUTES["ssh"]
    report = (await inspector(tmp_path, [route]).info("dev", route["name"])).value.routes[0]
    assert report.problem.code is code and words in report.problem.message


async def test_a_shell_that_hangs_is_killed_after_the_timeout(tmp_path: Path, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "30")
    report = (await inspector(tmp_path, [ROUTES["box"]], timeout=1.0).info("dev", "box")).value.routes[0]
    assert report.problem.code is ErrorCode.NETWORK and "no answer within 1 seconds" in report.problem.message


async def test_a_missing_program_did_not_start(tmp_path: Path, fakes, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    report = (await inspector(tmp_path, [ROUTES["ssh"]]).info("dev", "ssh")).value.routes[0]
    assert report.problem.code is ErrorCode.NETWORK and "did not start" in report.problem.message


async def test_a_shell_on_another_database_is_an_identity_mismatch(tmp_path: Path, fakes, monkeypatch):
    monkeypatch.setenv("FAKE_DB", "acme_test")
    found = inspector(tmp_path, [ROUTES["box"]])
    info = (await found.info("dev", "box")).value
    assert info.mismatch is not None and info.mismatch.code is ErrorCode.IDENTITY_MISMATCH
    assert (await found.modules("dev", route="box")).problems[0].code is ErrorCode.IDENTITY_MISMATCH


async def test_the_users_global_instance_needs_no_workspace_trust(tmp_path: Path, fakes):
    found = inspector(tmp_path, [], trusted=False)
    mine = parse_instance("mine", {"database": "acme_dev", "routes": [ROUTES["box"]]}).value
    store.save_instance(found.opened, mine, SettingsScope.GLOBAL)
    found.reload(store.open_run(tmp_path).value)
    assert (await found.info("mine")).value.routes[0].problem is None


# ---------------------------------------------------------------- an Odoo shell on a terminal (Instances > Odoo shell)
def test_with_a_terminal_each_route_attaches_one_and_drops_the_probe_s_quiet_option(tmp_path: Path):
    from turbodoo.services.routes import Target

    instance = parse_instance("dev", {"database": "acme_dev", "routes": list(ROUTES.values())}).value
    local, box, compose, ssh = instance.routes
    assert OdooShellAdapter().argv(Target(instance, local, tmp_path), terminal=True) == [
        str(tmp_path / "bin/odoo-bin"), "shell", "-d", "acme_dev", "-c", str(tmp_path / "odoo.conf")]
    assert DockerAdapter().argv(Target(instance, box, tmp_path), terminal=True) == [
        "docker", "exec", "-it", "acme-odoo-1", "odoo", "shell", "-d", "acme_dev", "-c", "/etc/odoo/odoo.conf"]
    assert DockerAdapter().argv(Target(instance, compose, tmp_path), terminal=True) == [
        "docker", "compose", "-f", str(tmp_path / "docker-compose.yml"), "exec", "odoo", "odoo", "shell", "-d",
        "acme_dev"]
    argv = SshAdapter().argv(Target(instance, ssh, tmp_path), terminal=True)
    assert argv[:10] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-t", "-p", "2222", "-l", "odoo"]
    assert shlex.split(argv[12]) == ["/opt/odoo dir/odoo-bin", "shell", "-d", "acme_dev"]


def test_interactive_is_an_explicit_true_on_shell_routes_only_and_is_written_back_only_when_true():
    from turbodoo.core.instances import dump_route

    shell = parse_instance("dev", {"database": "d", "routes": [{**ROUTES["box"], "interactive": True}]}).value
    assert shell.routes[0].interactive and dump_route(shell.routes[0])["interactive"] is True
    plain = parse_instance("dev", {"database": "d", "routes": [ROUTES["box"]]}).value
    assert not plain.routes[0].interactive and "interactive" not in dump_route(plain.routes[0])
    for value in ("yes", 1, None):
        outcome = parse_instance("dev", {"database": "d", "routes": [{**ROUTES["box"], "interactive": value}]})
        assert not outcome.ok and "interactive is true or false" in outcome.problems[0].message
    http = parse_instance("dev", {"database": "d", "routes": [{"name": "api", "kind": "json2",
                                                               "url": "https://erp.example.com", "interactive": True}]})
    assert not http.ok and "unknown settings" in http.problems[0].message


async def test_an_odoo_shell_opens_only_on_an_interactive_shell_route_of_a_trusted_workspace(tmp_path: Path):
    routes = [{**ROUTES["local"], "interactive": True}, ROUTES["box"]]
    (tmp_path / "t").mkdir()
    (tmp_path / "u").mkdir()
    trusted = inspector(tmp_path / "t", routes)
    assert [(i.name, r.name) for i, r in trusted.shell_routes()] == [("dev", "local")]
    target = await trusted.shell_target("dev", "local")
    assert target.ok and target.value.route.name == "local"
    for route, code in (("box", ErrorCode.UNSUPPORTED), ("api", ErrorCode.UNSUPPORTED), ("nope", ErrorCode.NO_ROUTE)):
        refused = await trusted.shell_target("dev", route)
        assert not refused.ok and refused.problems[0].code is code, route
    untrusted = inspector(tmp_path / "u", routes, trusted=False)
    refused = await untrusted.shell_target("dev", "local")
    assert not refused.ok and refused.problems[0].code is ErrorCode.NOT_TRUSTED
