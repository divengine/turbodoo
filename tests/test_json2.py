# SPDX-License-Identifier: GPL-3.0-or-later
"""The JSON-2 route (#6) against a fake Odoo on 127.0.0.1 that answers from tests/fixtures/json2.json: the
version and the key's user, bounded pages of models, fields and modules, every failure classified, the key
sent only where it belongs; then `turbodoo instance` from the command line, and the Instances window."""

from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from helpers import ROOT, wait_for
from turbodoo.cli import main as cli
from turbodoo.core.capabilities import Capability, PermissionKey, State
from turbodoo.core.problems import ErrorCode
from turbodoo.services import settings as store
from turbodoo.services.credentials import Secrets
from turbodoo.services.instances import Inspector

FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "json2.json").read_text(encoding="utf-8"))
KEY = "fake-api-key-5f2b8c"


class FakeOdoo:
    """An HTTP server on 127.0.0.1 answering like Odoo's JSON-2 from the fixtures; it records every request."""

    def __init__(self, series: str = "19.0") -> None:
        self.series = series
        self.requests: list[dict] = []
        self.override: dict[str, tuple[int, object, dict]] = {}  # path -> (status, body, headers)
        self.delay = 0.0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet
                pass

            def _answer(self, status: int, body: object, headers: dict | None = None) -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                fake.requests.append({"method": self.command, "path": self.path, "headers": dict(self.headers),
                                      "body": body})
                time.sleep(fake.delay)
                if self.path in fake.override:
                    self._answer(*fake.override[self.path])
                    return
                if self.command == "GET" and self.path == "/web/version":
                    self._answer(200, FIXTURES["version"][fake.series])
                    return
                if not self.path.startswith("/json/2/") or self.command != "POST":
                    self._answer(404, b"<html>404 Not Found</html>")
                    return
                if self.headers.get("Authorization") != f"bearer {KEY}":
                    self._answer(**FIXTURES["errors"]["invalid_key"])
                    return
                model, method = self.path[len("/json/2/"):].split("/")
                if model == "res.users" and method == "context_get":
                    self._answer(200, FIXTURES["context_get"])
                elif model in ("ir.model", "ir.module.module") and method == "search_count":
                    self._answer(200, len(FIXTURES[model]))
                elif model in ("ir.model", "ir.module.module") and method == "search_read":
                    rows = FIXTURES[model][body["offset"]:body["offset"] + body["limit"]]
                    self._answer(200, [{k: r[k] for k in ["id", *body["fields"]]} for r in rows])
                elif model == "res.partner" and method == "fields_get":
                    self._answer(200, FIXTURES["fields_get"])
                else:
                    self._answer(**FIXTURES["errors"]["unknown_model"])

            do_GET = do_POST = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def odoo():
    server = FakeOdoo()
    yield server
    server.close()


def inspector_for(tmp_path: Path, url: str, *, database: str | None = "acme", key: str | None = KEY,
                  timeout: float = 5.0) -> Inspector:
    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True, exist_ok=True)
    route = {"name": "api", "kind": "json2", "url": url, "credential": {"provider": "env", "variable": "ODOO_KEY"}}
    instance = {"routes": [route], **({"database": database} if database else {})}
    (root / ".turbodoo" / "settings.json").write_text(json.dumps({"schema": 1, "instances": {"dev": instance}}))
    secrets = Secrets(environ={"ODOO_KEY": key} if key else {})
    return Inspector(store.open_run(root).value, secrets, interactive=False, timeout=timeout)


# ---------------------------------------------------------------- identity
@pytest.mark.parametrize("series", ["19.0", "20.0", "saas~19.1"])
async def test_the_probe_reads_the_version_and_the_keys_user(tmp_path: Path, series: str):
    server = FakeOdoo(series)
    try:
        info = (await inspector_for(tmp_path, server.url).info("dev")).value
    finally:
        server.close()
    report = info.routes[0]
    assert report.problem is None and report.adapter == "available"
    identity = report.report.identity
    assert identity.version.reported == series and identity.user_id == 2 and identity.database == "acme"
    assert report.report.capability(Capability.API_JSON2).state is State.SUPPORTED
    version, context = server.requests
    assert version["method"] == "GET" and "Authorization" not in version["headers"]  # no key where none is needed
    assert context["path"] == "/json/2/res.users/context_get" and context["body"] == {}
    headers = context["headers"]
    assert headers["Authorization"] == f"bearer {KEY}" and headers["X-Odoo-Database"] == "acme"
    assert headers["Content-Type"] == "application/json" and headers["User-Agent"].startswith("turbodoo/")
    assert KEY not in json.dumps(info.to_dict())


async def test_without_a_database_none_is_sent_nor_claimed(tmp_path: Path, odoo: FakeOdoo):
    info = (await inspector_for(tmp_path, odoo.url, database=None).info("dev")).value
    assert info.routes[0].report.identity.database is None
    assert "X-Odoo-Database" not in odoo.requests[1]["headers"]


async def test_odoo_18_has_no_json2(tmp_path: Path):
    server = FakeOdoo("18.0")
    try:
        info = (await inspector_for(tmp_path, server.url).info("dev")).value
    finally:
        server.close()
    assert info.routes[0].problem.code is ErrorCode.UNSUPPORTED and len(server.requests) == 1


# ---------------------------------------------------------------- pages
async def test_models_modules_and_fields_are_bounded_pages(tmp_path: Path, odoo: FakeOdoo):
    inspector = inspector_for(tmp_path, odoo.url)
    models = (await inspector.models("dev", offset=1, limit=1)).value
    assert [m["model"] for m in models.page.items] == ["res.partner"] and models.page.total == 3
    assert models.page.next_offset == 2 and models.user_id == 2 and models.route == "api"
    read = next(r for r in odoo.requests if r["path"] == "/json/2/ir.model/search_read")
    assert read["body"] == {"domain": [], "fields": ["model", "name", "state", "transient"], "offset": 1,
                            "limit": 1, "order": "model"}
    assert (await inspector.models("dev", limit=10_000)).value.page.limit == 500  # never more than a page
    modules = (await inspector.modules("dev")).value
    assert [m["name"] for m in modules.page.items] == ["base", "rpc"] and modules.page.next_offset is None
    fields = (await inspector.fields("dev", "res.partner", limit=2)).value
    assert [f["name"] for f in fields.page.items] == ["display_name", "name"] and fields.page.total == 3
    assert fields.page.items[0]["store"] is False
    session = inspector.session("dev").route("api")
    assert session.report.permission(PermissionKey("res.partner", "fields_get")).state is State.SUPPORTED


# ---------------------------------------------------------------- failures, classified
async def test_a_wrong_key_is_authentication_and_never_echoed(tmp_path: Path, odoo: FakeOdoo):
    odoo.override["/json/2/res.users/context_get"] = (401, {**FIXTURES["errors"]["invalid_key"]["body"],
                                                           "message": "Invalid apikey wrong-key-123"}, {})
    inspector = inspector_for(tmp_path, odoo.url, key="wrong-key-123")
    report = (await inspector.info("dev")).value.routes[0]
    assert report.problem.code is ErrorCode.AUTHENTICATION and "wrong-key-123" not in json.dumps(report.to_dict())
    assert "Traceback" not in json.dumps(report.to_dict())  # Odoo's debug field is never read


async def test_an_access_error_marks_that_model_and_method_only(tmp_path: Path, odoo: FakeOdoo):
    odoo.override["/json/2/ir.model/search_count"] = (403, FIXTURES["errors"]["access_error"]["body"], {})
    inspector = inspector_for(tmp_path, odoo.url)
    outcome = await inspector.models("dev")
    problem = outcome.problems[0]
    assert problem.code is ErrorCode.ACCESS_DENIED and (problem.model, problem.method) == ("ir.model", "search_count")
    assert "Role / Administrator" not in problem.message  # the first line only
    assert (await inspector.modules("dev")).ok  # another model is unaffected


@pytest.mark.parametrize("override, code", [
    ({"/json/2/res.users/context_get": (404, b"<html>no database</html>", {})}, ErrorCode.API_UNAVAILABLE),
    ({"/web/version": (200, b"<html>a web page</html>", {})}, ErrorCode.UNEXPECTED_RESPONSE),
    ({"/web/version": (302, b"", {"Location": "https://elsewhere.example.net/web/version?token=x"})},
     ErrorCode.UNEXPECTED_RESPONSE),
    ({"/json/2/res.users/context_get": (500, FIXTURES["errors"]["server_error"]["body"], {})},
     ErrorCode.UNEXPECTED_RESPONSE),
    ({"/json/2/res.users/context_get": (503, b"busy", {})}, ErrorCode.NETWORK),
    ({"/json/2/res.users/context_get": (200, b"[" + b"1," * 5000 + b"1]", {})}, ErrorCode.UNEXPECTED_RESPONSE),
])
async def test_what_the_server_says_is_classified(tmp_path: Path, odoo: FakeOdoo, override, code):
    odoo.override.update(override)
    inspector = inspector_for(tmp_path, odoo.url)
    inspector.adapters[next(iter(inspector.adapters))].max_bytes = 4096
    report = (await inspector.info("dev")).value.routes[0]
    assert report.problem.code is code
    assert "token=x" not in report.problem.message and len(odoo.requests) <= 2  # a redirect is never followed


async def test_an_unknown_model_is_unsupported(tmp_path: Path, odoo: FakeOdoo):
    outcome = await inspector_for(tmp_path, odoo.url).fields("dev", "x.nope")
    assert outcome.problems[0].code is ErrorCode.UNSUPPORTED
    outcome = await inspector_for(tmp_path, odoo.url).fields("dev", "../web/version")
    assert outcome.problems[0].code is ErrorCode.UNSUPPORTED and "not a model name" in outcome.problems[0].message


async def test_no_answer_is_a_network_problem(tmp_path: Path, odoo: FakeOdoo):
    closed = FakeOdoo()
    closed.close()
    report = (await inspector_for(tmp_path, closed.url).info("dev")).value.routes[0]
    assert report.problem.code is ErrorCode.NETWORK
    odoo.delay = 1.0
    report = (await inspector_for(tmp_path, odoo.url, timeout=0.2).info("dev")).value.routes[0]
    assert report.problem.code is ErrorCode.NETWORK


async def test_plain_http_never_goes_through_a_proxy(tmp_path: Path, odoo: FakeOdoo, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # would receive the key in clear
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    assert (await inspector_for(tmp_path, odoo.url).info("dev")).value.routes[0].problem is None


# ---------------------------------------------------------------- the command line
def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    return cli.main(list(argv), out=out, err=err), out.getvalue(), err.getvalue()


def test_instance_commands_end_to_end(tmp_path: Path, odoo: FakeOdoo, monkeypatch):
    inspector_for(tmp_path, odoo.url)  # writes the workspace
    workspace = str(tmp_path / "ws")
    monkeypatch.setenv("CI_ODOO_KEY", KEY)
    monkeypatch.delenv("ODOO_KEY", raising=False)
    code, out, err = run("instance", "info", "dev", "--workspace", workspace, "--json")
    assert code == 1 and "ODOO_KEY is not set" in err  # the configured variable, and nothing else
    code, out, err = run("instance", "info", "dev", "--workspace", workspace, "--credential-env", "CI_ODOO_KEY",
                         "--json")
    data = json.loads(out)
    assert code == 0 and data["consistent"] and data["routes"][0]["server"]["series"] == "19.0"
    assert data["routes"][0]["support"] == "initial_target" and data["instance"]["defined_in"] == "workspace"
    code, out, err = run("instance", "models", "dev", "--workspace", workspace, "--credential-env", "CI_ODOO_KEY",
                         "--limit", "2")
    assert code == 0 and "res.partner" in out and "more: --offset 2" in out
    code, out, _err = run("instance", "fields", "dev", "res.partner", "--workspace", workspace,
                          "--credential-env", "CI_ODOO_KEY", "--json")
    assert code == 0 and json.loads(out)["total"] == 3
    code, out, _err = run("instance", "modules", "dev", "--workspace", workspace, "--credential-env", "CI_ODOO_KEY")
    assert code == 0 and "rpc" in out
    code, out, err = run("instance", "models", "nope", "--workspace", workspace)
    assert code == 1 and "no instance named nope" in err
    code, out, err = run("instance", "info", "dev")  # no --workspace: the global settings only
    assert code == 1 and "no instance named dev" in err
    every = "".join(r["path"] for r in odoo.requests)
    assert KEY not in every


# ---------------------------------------------------------------- the interface
@pytest.mark.timeout(60)
async def test_the_instances_window_shows_the_identity_the_models_and_a_models_fields(tmp_path: Path,
                                                                                      odoo: FakeOdoo):
    from textual_vision.constants import Command

    from turbodoo.tui.app import TurbodooApp
    from turbodoo.tui.instances import CM_INSPECT, InstanceWindow, PickDialog

    inspector_for(tmp_path, odoo.url)
    folder = (tmp_path / "ws").resolve()
    app = TurbodooApp(folder)
    app.secrets = Secrets(environ={"ODOO_KEY": KEY})
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_for(pilot, lambda: app.opened is not None and app.opened.root == folder, what="the workspace")
        app.run_command(CM_INSPECT)
        pick = await wait_for_dialog(pilot, app, PickDialog)
        assert pick.names == ["dev"]
        pick.end_modal(Command.OK)
        await wait_for(pilot, lambda: any(isinstance(w, InstanceWindow) for w in app.windows()), what="window")
        window = next(w for w in app.windows() if isinstance(w, InstanceWindow))
        await wait_for(pilot, lambda: any("res.partner" in t for t in window.texts()), what="the models")
        text = "\n".join(window.texts())
        assert "Odoo 19.0" in text and "user 2" in text and KEY not in text
        window.activate(next(i for i, t in enumerate(window.texts()) if "res.partner" in t))
        await wait_for(pilot, lambda: any("parent_id" in t for t in window.texts()), what="the fields")
        assert any("many2one" in t and "res.partner" in t for t in window.texts())


async def wait_for_dialog(pilot, app, cls):
    await wait_for(pilot, lambda: isinstance(getattr(app.screen, "dialog", None), cls)
                   and app.screen.dialog.is_mounted, what=cls.__name__)
    return app.screen.dialog
