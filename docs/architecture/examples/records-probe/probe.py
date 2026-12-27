#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Records R0: which ORM methods a JSON-2 route really offers, on a throwaway database with synthetic data.

    python3 probe.py --url http://127.0.0.1:8197 --db turbodoo_r0_19 --seed keys.json > results.jsonl

Standard library only. ``keys.json`` is what seed.py printed (API keys and record ids). Each line of the output is
one call: the case, who called, ``POST /json/2/<model>/<method>``, the HTTP status, the outcome (ok, denied,
unsupported, invalid, error) and a short summary of the answer. Keys, tracebacks and record values beyond the
summary are never written. The only writes are on records named "R0 Synthetic ..." made by seed.py or by the
probe itself, and the probe deletes what it creates.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

OUTCOME = {200: "ok", 401: "denied", 403: "denied", 404: "unsupported", 422: "invalid"}


class Probe:
    def __init__(self, url: str, db: str, keys: dict, ids: dict) -> None:
        self.url, self.db, self.keys, self.ids = url.rstrip("/"), db, keys, ids
        self.results: list[dict] = []

    def call(self, case: str, who: str | None, model: str, method: str, summary=None, *, key: str | None = None,
             **params):
        headers = {"Content-Type": "application/json; charset=utf-8", "X-Odoo-Database": self.db,
                   "User-Agent": "turbodoo-records-r0-probe"}
        token = key if key is not None else (self.keys.get(who) if who else None)
        if token:
            headers["Authorization"] = f"bearer {token}"
        request = urllib.request.Request(f"{self.url}/json/2/{model}/{method}", data=json.dumps(params).encode(),
                                         headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status, body = response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read()
            try:
                body = json.loads(raw)
            except ValueError:
                body = {"message": raw[:200].decode(errors="replace")}
        line = {"case": case, "who": who or "nobody", "call": f"{model}.{method}", "status": status,
                "outcome": OUTCOME.get(status, "error")}
        if status == 200:
            try:
                line["summary"] = summary(body) if summary else short(body)
            except Exception as exc:  # noqa: BLE001  (a summary must not stop the probe)
                line["summary"] = f"unexpected shape: {type(exc).__name__}"
        else:
            body = body if isinstance(body, dict) else {}
            line["error"] = body.get("name") or ""
            line["message"] = (body.get("message") or "").splitlines()[0][:160] if body.get("message") else ""
            line["has_debug"] = bool(body.get("debug"))
        self.results.append(line)
        print(json.dumps(line), flush=True)
        return body if status == 200 else None


def short(value, depth: int = 0):
    """A shape, not the data: types, lengths and keys."""
    if isinstance(value, dict):
        return {k: short(v, depth + 1) for k, v in list(value.items())[:12]} if depth < 2 else f"dict[{len(value)}]"
    if isinstance(value, list):
        return f"list[{len(value)}]" if depth or len(value) != 1 else [short(value[0], depth + 1)]
    if isinstance(value, str):
        return f"str[{len(value)}]"
    return value


def run(p: Probe) -> None:
    ids = p.ids
    parent, child, of_b, country = ids["parent"], ids["child"], ids["partner_of_b"], ids["country"]
    a, b = ids["company_a"], ids["company_b"]
    synthetic = [["name", "=like", "R0 Synthetic%"]]

    # Authentication and key scope
    p.call("auth: no key", None, "res.users", "context_get")
    p.call("auth: wrong key", "r0_user", "res.users", "context_get", key="0" * 40)
    p.call("auth: key with scope rpc", "r0_user", "res.users", "context_get", lambda r: sorted(r))
    if p.keys.get("r0_user_global"):
        p.call("auth: global key (scope NULL)", "r0_user_global", "res.users", "context_get", lambda r: sorted(r))

    # Metadata
    p.call("fields_get: attributes", "r0_user", "res.partner", "fields_get",
           lambda r: {"fields": len(r), "child_ids": r["child_ids"], "name": r["name"]},
           attributes=["string", "type", "relation", "required", "readonly", "store", "groups"])
    p.call("get_views: form, list, search", "r0_user", "res.partner", "get_views",
           lambda r: {"views": {k: {"arch": len(v["arch"]), "id": bool(v.get("id"))} for k, v in r["views"].items()},
                      "models": sorted(r["models"])[:6], "partner_fields": len(r["models"]["res.partner"]["fields"])},
           views=[[False, "form"], [False, "list"], [False, "search"]], options={"load_filters": True})
    p.call("get_views: model with no view of its own", "r0_admin", "res.users.apikeys.description", "get_views",
           lambda r: {k: len(v["arch"]) for k, v in r["views"].items()}, views=[[False, "form"]], options={})

    # Reading
    p.call("web_search_read: page and count", "r0_user", "res.partner", "web_search_read",
           lambda r: {"length": r["length"], "records": len(r["records"]), "first": sorted(r["records"][0])},
           domain=synthetic, specification={"name": {}, "parent_id": {"fields": {"display_name": {}}}},
           offset=0, limit=5, order="name", count_limit=1000)
    p.call("web_read: one2many limited", "r0_user", "res.partner", "web_read",
           lambda r: {"child_ids": len(r[0]["child_ids"]),
                      "with_fields": sum(1 for c in r[0]["child_ids"] if len(c) > 1),
                      "id_only": sum(1 for c in r[0]["child_ids"] if list(c) == ["id"])},
           ids=[parent], specification={"name": {}, "child_ids": {"fields": {"name": {}}, "limit": 10, "order": "name"}})
    p.call("web_read: one2many ids only", "r0_user", "res.partner", "web_read",
           lambda r: {"child_ids": short(r[0]["child_ids"])}, ids=[parent], specification={"child_ids": {}})
    p.call("web_read: binary as size", "r0_user", "res.partner", "web_read",
           lambda r: {"image_1920": type(r[0]["image_1920"]).__name__}, ids=[parent],
           specification={"image_1920": {}}, context={"bin_size": True})
    p.call("web_read: binary with content, as size", "r0_user", "res.partner", "web_read",
           lambda r: {"avatar_128": short(r[0]["avatar_128"])}, ids=[parent], specification={"avatar_128": {}},
           context={"bin_size": True})
    p.call("web_search_read: count stops at count_limit", "r0_user", "res.partner", "web_search_read",
           lambda r: {"length": r["length"], "records": len(r["records"])}, domain=synthetic,
           specification={"name": {}}, limit=5, count_limit=20)
    p.call("search_count", "r0_user", "res.partner", "search_count", domain=synthetic)
    p.call("name_search", "r0_user", "res.partner", "name_search", lambda r: {"results": len(r)},
           name="R0 Synthetic Ch", limit=5)
    p.call("get_metadata", "r0_user", "res.partner", "get_metadata", lambda r: sorted(r[0]), ids=[child])
    p.call("get_external_id: a record from data", "r0_user", "res.company", "get_external_id", ids=[a])
    p.call("get_external_id: a record without one", "r0_user", "res.partner", "get_external_id", ids=[child])
    p.call("has_access: write a partner", "r0_user", "res.partner", "has_access", ids=[child], operation="write")
    p.call("has_access: write a country", "r0_user", "res.country", "has_access", ids=[country], operation="write")

    # Defaults and onchange, which save nothing
    p.call("default_get", "r0_user", "res.partner", "default_get", lambda r: sorted(r),
           fields=["name", "type", "active", "company_id", "lang", "tz"])
    spec = {"parent_id": {"fields": {"display_name": {}}}, "type": {}, "street": {}, "city": {}, "zip": {},
            "country_id": {"fields": {"display_name": {}}}}
    p.call("onchange: new record, parent_id", "r0_user", "res.partner", "onchange",
           lambda r: {"value": sorted(r.get("value", {})), "warning": bool(r.get("warning"))},
           values={"name": "R0 Synthetic Draft", "type": "contact", "parent_id": parent},
           field_names=["parent_id"], fields_spec=spec)
    p.call("onchange: first call on a new record", "r0_user", "res.partner", "onchange",
           lambda r: {"value": sorted(r.get("value", {}))[:12]}, values={}, field_names=[],
           fields_spec={"name": {}, "type": {}, "company_id": {"fields": {"display_name": {}}}, "active": {}})
    p.call("onchange: existing record", "r0_user", "res.partner", "onchange",
           lambda r: {"value": sorted(r.get("value", {}))}, ids=[child],
           values={"name": "R0 Synthetic Child (draft)"}, field_names=["name"], fields_spec={"name": {}, "email": {}})
    p.call("onchange: new record, parent_id (may create)", "r0_admin", "res.partner", "onchange",
           lambda r: {"value": sorted(r.get("value", {})), "warning": bool(r.get("warning"))},
           values={"name": "R0 Synthetic Draft", "type": "contact", "parent_id": parent},
           field_names=["parent_id"], fields_spec=spec)
    p.call("onchange: first call on a new record (may create)", "r0_admin", "res.partner", "onchange",
           lambda r: {"value": sorted(r.get("value", {}))}, values={}, field_names=[],
           fields_spec={"name": {}, "type": {}, "company_id": {"fields": {"display_name": {}}}, "active": {}})
    p.call("onchange: existing record (may write)", "r0_admin", "res.partner", "onchange",
           lambda r: {"value": sorted(r.get("value", {}))}, ids=[child],
           values={"parent_id": False}, field_names=["parent_id"], fields_spec=spec)
    p.call("onchange: nothing was saved", "r0_user", "res.partner", "web_read",
           lambda r: {"unchanged": r[0]["name"] == "R0 Synthetic Child" and r[0]["parent_id"] == parent},
           ids=[child], specification={"name": {}, "parent_id": {}})
    p.call("onchange: nothing was created", "r0_admin", "res.partner", "search_count",
           domain=[["name", "=", "R0 Synthetic Draft"]])

    # Access rights, record rules and companies
    p.call("denied: model without read access", "r0_user", "ir.config_parameter", "web_search_read",
           domain=[], specification={"key": {}}, limit=1)
    p.call("denied: record of another company (record rule)", "r0_user", "res.partner", "web_read",
           ids=[of_b], specification={"name": {}})
    p.call("denied: company not allowed for the user", "r0_user", "res.partner", "web_search_read",
           domain=[], specification={"name": {}}, limit=1, context={"allowed_company_ids": [b]})
    p.call("companies: both allowed in context", "r0_multi", "res.partner", "web_read",
           lambda r: {"read": len(r)}, ids=[of_b], specification={"name": {}}, context={"allowed_company_ids": [a, b]})
    p.call("companies: no allowed_company_ids in context", "r0_multi", "res.partner", "web_read",
           lambda r: {"read": len(r)}, ids=[of_b], specification={"name": {}})
    p.call("denied: write without write access", "r0_user", "res.country", "web_save",
           ids=[country], vals={"name": "R0 must not change"}, specification={"name": {}})

    # Methods JSON-2 refuses
    p.call("unsupported: private method", "r0_user", "res.partner", "_compute_display_name", ids=[child])
    p.call("unsupported: @api.private method", "r0_user", "res.partner", "check_access", ids=[child],
           operation="read")
    p.call("unsupported: no such method", "r0_user", "res.partner", "no_such_method")
    p.call("unsupported: no such model", "r0_user", "x.no.such.model", "search_count", domain=[])
    p.call("invalid: model method called with ids", "r0_user", "res.partner", "fields_get", ids=[child])
    p.call("invalid: unknown parameter", "r0_user", "res.partner", "web_read", ids=[child],
           specification={"name": {}}, no_such_parameter=1)

    # Writes, on synthetic records only
    p.call("web_save: as r0_user", "r0_user", "res.partner", "web_save",
           lambda r: {"saved": len(r), "fields": sorted(r[0])}, ids=[child], vals={"function": "R0 probe (user)"},
           specification={"function": {}, "write_date": {}})
    p.call("web_save: as r0_admin", "r0_admin", "res.partner", "web_save",
           lambda r: {"saved": len(r), "fields": sorted(r[0])}, ids=[child], vals={"function": "R0 probe (admin)"},
           specification={"function": {}, "write_date": {}})
    p.call("web_save: last writer wins", "r0_admin", "res.partner", "web_save",
           lambda r: {"function": r[0]["function"]}, ids=[child], vals={"function": "R0 probe (second)"},
           specification={"function": {}})
    created = p.call("web_save: create", "r0_admin", "res.partner", "web_save",
                     lambda r: {"created": len(r), "fields": sorted(r[0])},
                     vals={"name": "R0 Synthetic Created", "parent_id": parent, "type": "contact"},
                     specification={"name": {}, "street": {}, "parent_id": {"fields": {"display_name": {}}}})
    p.call("invalid: constraint refused (ValidationError)", "r0_admin", "res.partner", "web_save",
           vals={"name": False, "type": "contact"}, specification={"name": {}})
    if created:
        p.call("cleanup: delete what the probe created", "r0_admin", "res.partner", "unlink", ids=[created[0]["id"]])
    p.call("cleanup: nothing left from the probe", "r0_admin", "res.partner", "search_count",
           domain=[["name", "=", "R0 Synthetic Created"]])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--seed", required=True, help="the JSON seed.py printed")
    args = parser.parse_args()
    with open(args.seed, encoding="utf-8") as handle:
        seed = json.load(handle)
    run(Probe(args.url, args.db, seed["keys"], seed["ids"]))


if __name__ == "__main__":
    sys.exit(main())
