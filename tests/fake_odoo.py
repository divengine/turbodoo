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
        # OQL (docs/architecture/oql.md): records kept in memory, their models' fields_get, refused (model, method)
        self.records: dict[str, list[dict]] = {}
        self.fields: dict[str, dict] = {}
        self.denied: set[tuple[str, str]] = set()
        self.user = {"id": 2, "login": "api@example.com", "tz": "Europe/Brussels", "company_id": [1, "Acme"]}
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
                if (model, method) in fake.denied:
                    self._answer(**FIXTURES["errors"]["access_error"])
                    return
                answer = fake.oql(model, method, body or {})
                if answer is not None:
                    self._answer(*answer)
                    return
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

    # ------------------------------------------------------------ OQL's methods, on self.records
    def oql(self, model: str, method: str, body: dict) -> tuple[int, object] | None:
        """The answer to one of OQL's calls, or None for the fixtures' answers."""
        if method == "fields_get" and model in self.fields:
            return 200, self.fields[model]
        if model == "res.users" and method == "read" and model not in self.records:
            return 200, [{"id": self.user["id"], **{f: self.user.get(f) for f in body["fields"]}}]
        if model not in self.records:
            return None
        rows = self.records[model]
        if method == "search_count":
            return 200, len(self.match(model, body["domain"]))
        if method == "web_search_read":
            found = self.ordered(self.match(model, body["domain"]), body.get("order"))
            page = found[body["offset"]:body["offset"] + body["limit"] if body["limit"] else None]
            return 200, {"length": len(found), "records": [self.shape(model, r, body["specification"]) for r in page]}
        if method == "formatted_read_group":
            return 200, self.groups(model, body)
        if method == "search":
            found = sorted(r["id"] for r in self.match(model, body["domain"]))
            return 200, found[:body["limit"]] if body.get("limit") else found
        if method == "read":
            by_id = {r["id"]: r for r in rows}
            missing = [i for i in body["ids"] if i not in by_id]
            if missing:
                return 422, self.missing(model, missing)
            return 200, [{"id": i, **{f: self.value(model, by_id[i], f) for f in body["fields"]}} for i in body["ids"]]
        if method == "write":
            by_id = {r["id"]: r for r in rows}
            missing = [i for i in body["ids"] if i not in by_id]
            if missing:
                return 422, self.missing(model, missing)
            for i in body["ids"]:
                by_id[i].update(body["vals"])
            return 200, True
        if method == "create":
            start = max((r["id"] for r in rows), default=0) + 1
            created = []
            for n, vals in enumerate(body["vals_list"]):
                rows.append({"id": start + n, **vals})
                created.append(start + n)
            return 200, created
        if method == "unlink":
            ids = set(body["ids"])
            self.records[model] = [r for r in rows if r["id"] not in ids]
            return 200, True
        return None

    @staticmethod
    def missing(model: str, ids: list[int]) -> dict:
        return {"name": "odoo.exceptions.MissingError",
                "message": f"Record does not exist or has been deleted. (Records: {model}{tuple(ids)})"}

    def relation(self, model: str, name: str) -> str | None:
        return (self.fields.get(model, {}).get(name) or {}).get("relation")

    def name_of(self, model: str, record_id: object) -> str | None:
        for r in self.records.get(model, []):
            if r["id"] == record_id:
                return r.get("display_name") or r.get("name")
        return None

    def value(self, model: str, record: dict, name: str) -> object:
        """read's value: a many2one as [id, name], an empty field as False."""
        value = record.get(name, False)
        if name == "display_name":
            return record.get("display_name") or record.get("name") or False
        target = self.relation(model, name)
        if target and isinstance(value, int) and not isinstance(value, bool):
            return [value, self.name_of(target, value)]
        return False if value is None else value

    def path_value(self, model: str, record: dict, path: str) -> object:
        head, _, rest = path.partition(".")
        value = record.get(head, False) if head != "display_name" else self.value(model, record, head)
        if not rest:
            return value
        target = self.relation(model, head)
        linked = next((r for r in self.records.get(target or "", []) if r["id"] == value), None)
        return self.path_value(target, linked, rest) if linked is not None else False

    def test(self, model: str, record: dict, term: list) -> bool:
        path, op, value = term
        actual = self.path_value(model, record, path)
        if actual is None:
            actual = False
        if op == "=":
            return actual == value
        if op == "!=":
            return actual != value
        if op in ("in", "not in"):
            return (actual in value) == (op == "in")
        if op in ("ilike", "not ilike", "like", "=ilike"):
            needle = str(value).replace("%", "").lower()
            found = isinstance(actual, str) and needle in actual.lower()
            return found != (op == "not ilike")
        if actual is False:
            return False
        return {">": actual > value, ">=": actual >= value, "<": actual < value, "<=": actual <= value}[op]

    def match(self, model: str, domain: list) -> list[dict]:
        def evaluate(tokens: list, record: dict) -> bool:
            token = tokens.pop(0)
            if token == "!":
                return not evaluate(tokens, record)
            if token in ("&", "|"):
                left, right = evaluate(tokens, record), evaluate(tokens, record)
                return (left and right) if token == "&" else (left or right)
            return self.test(model, record, token)

        def keeps(record: dict) -> bool:
            tokens = list(domain)
            result = True
            while tokens:  # implicit AND between top-level terms
                result = evaluate(tokens, record) and result
            return result

        return [r for r in self.records[model] if keeps(r)]

    @staticmethod
    def ordered(rows: list[dict], order: str | None) -> list[dict]:
        rows = sorted(rows, key=lambda r: r["id"])
        for part in reversed([p.split() for p in (order or "").split(",") if p.strip()]):
            rows.sort(key=lambda r: (r.get(part[0]) is None, r.get(part[0])), reverse=part[-1] == "desc")
        return rows

    def shape(self, model: str, record: dict, specification: dict) -> dict:
        out = {}
        for name, sub in specification.items():
            value = record.get(name, False)
            target = self.relation(model, name)
            if target and isinstance(value, int) and not isinstance(value, bool):
                linked = next((r for r in self.records.get(target, []) if r["id"] == value), {"id": value})
                out[name] = {"id": value, **self.shape(target, linked, sub.get("fields", {}))}
            elif name == "display_name":
                out[name] = self.value(model, record, name)
            else:
                out[name] = False if value is None else value
        return out

    def groups(self, model: str, body: dict) -> list[dict]:
        found = self.match(model, body["domain"])
        buckets: dict[tuple, list[dict]] = {}
        for r in found:
            buckets.setdefault(tuple(r.get(g, False) for g in body["groupby"]), []).append(r)
        result = []
        for key, members in buckets.items():
            row: dict = {}
            for g, v in zip(body["groupby"], key):
                target = self.relation(model, g)
                row[g] = [v, self.name_of(target, v)] if target and v else v
            for spec in body["aggregates"]:
                if spec == "__count":
                    row[spec] = len(members)
                else:
                    name, func = spec.split(":")
                    values = [m.get(name) or 0 for m in members]
                    row[spec] = {"sum": sum, "max": max, "min": min, "count": len,
                                 "avg": lambda v: sum(v) / len(v)}[func](values)
            result.append(row)
        if body.get("order"):
            key, *direction = body["order"].split(",")[0].split()
            result.sort(key=lambda r: r[key][1] if isinstance(r[key], list) else r[key],
                        reverse=direction == ["desc"])
        return result[body["offset"]:body["offset"] + body["limit"] if body["limit"] else None]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def inspector_for(tmp_path: Path, url: str, *, database: str | None = "acme", key: str | None = KEY,
                  timeout: float = 5.0, writes: bool = False, trusted: bool = False) -> Inspector:
    root = tmp_path / "ws"
    (root / ".turbodoo").mkdir(parents=True, exist_ok=True)
    route = {"name": "api", "kind": "json2", "url": url, "credential": {"provider": "env", "variable": "ODOO_KEY"},
             **({"writes": True} if writes else {})}
    instance = {"routes": [route], **({"database": database} if database else {})}
    (root / ".turbodoo" / "settings.json").write_text(json.dumps({"schema": 1, "instances": {"dev": instance}}))
    if trusted:
        store.trust(root)
    secrets = Secrets(environ={"ODOO_KEY": key} if key else {})
    return Inspector(store.open_run(root).value, secrets, interactive=False, timeout=timeout)
