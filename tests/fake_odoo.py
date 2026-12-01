# SPDX-License-Identifier: GPL-3.0-or-later
"""A fake Odoo JSON-2 server on 127.0.0.1 answering from tests/fixtures/json2.json, and a workspace that names it.

Shared by tests/test_json2.py (#6), tests/test_livemodels.py (#36) and the acceptance journeys: no real
endpoint, key or data.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from helpers import ROOT
from turbodoo.services import settings as store
from turbodoo.services.credentials import Secrets
from turbodoo.services.instances import Inspector

FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "json2.json").read_text(encoding="utf-8"))
KEY = "fake-api-key-5f2b8c"
TABLES = ("ir.model", "ir.module.module", "ir.model.fields")


def matching(model: str, domain: list) -> list[dict]:
    """The fixture's rows of ``model`` that a domain of ``[field, "=", value]`` terms keeps."""
    return [r for r in FIXTURES[model] if all(r.get(f) == v for f, op, v in domain if op == "=")]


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
                elif model in TABLES and method == "search_count":
                    self._answer(200, len(matching(model, body["domain"])))
                elif model in TABLES and method == "search_read":
                    rows = matching(model, body["domain"])[body["offset"]:body["offset"] + body["limit"]]
                    self._answer(200, [{k: r[k] for k in ["id", *body["fields"]]} for r in rows])
                elif model == "res.partner" and method == "fields_get":
                    self._answer(200, FIXTURES["fields_get"])
                elif model in FIXTURES["fields_get_more"] and method == "fields_get":
                    self._answer(200, FIXTURES["fields_get_more"][model])
                else:
                    self._answer(**FIXTURES["errors"]["unknown_model"])

            do_GET = do_POST = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def inspector_for(tmp_path: Path, url: str, *, database: str | None = "acme", key: str | None = KEY,
                  timeout: float = 5.0) -> Inspector:
    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True, exist_ok=True)
    route = {"name": "api", "kind": "json2", "url": url, "credential": {"provider": "env", "variable": "ODOO_KEY"}}
    instance = {"routes": [route], **({"database": database} if database else {})}
    (root / ".turbodoo" / "settings.json").write_text(json.dumps({"schema": 1, "instances": {"dev": instance}}))
    secrets = Secrets(environ={"ODOO_KEY": key} if key else {})
    return Inspector(store.open_run(root).value, secrets, interactive=False, timeout=timeout)
