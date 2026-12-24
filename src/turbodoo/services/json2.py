# SPDX-License-Identifier: GPL-3.0-or-later
"""The JSON-2 route: Odoo 19 and 20's external API, with the standard library only (#6). It reads, and it
changes records only for OQL, through ``call`` and the gate's ``CONFIRM`` (docs/architecture/oql.md, 6).

What Odoo serves, read in the 19.0 and 20.0 sources (``addons/rpc/controllers``, ``odoo/http``):

- ``GET /web/version`` (also ``/json/version``), ``auth='none'``: ``{"version_info": [...], "version":
  "19.0"}``. No key is sent there.
- ``POST /json/2/<model>/<method>``, ``auth='bearer'``: ``Authorization: bearer <API key>``, a JSON object
  of named arguments (``ids``, ``context`` and the method's own), the method's result as JSON. Odoo 20
  checks the key's scope ``rpc``; 19 asks for a key without scope.
- ``X-Odoo-Database`` selects the database when the server has several. Without a session cookie Odoo
  opens that database when its ``dbfilter`` allows it, or no database at all, and then ``/json/2`` does not
  exist (404): an authenticated answer therefore comes from that database, which is how the route reports
  its database (U8 of docs/architecture/targets-and-capabilities.md).
- Errors are JSON ``{"name", "message", "arguments", "context", "debug"}`` with the status of the
  exception: 401 ``werkzeug.exceptions.Unauthorized`` (a wrong or missing key), 403
  ``odoo.exceptions.AccessError`` (the key's user may not), 404 ``werkzeug.exceptions.NotFound`` (an
  unknown model or method), 422 for a bad call. ``debug`` (a traceback) is never read.

What this adapter does with them: ``probe`` reads the version and ``res.users/context_get`` (the key's user);
``models`` (``ir.model``), ``modules`` (``ir.module.module``) and ``fields`` (``fields_get``) read one
bounded page each; so do ``catalogue`` (``ir.model`` with the modules that own each model) and
``field_modules`` (one model's ``ir.model.fields``, with the modules that own each field); ``call`` sends one of
``OQL_METHODS`` with its named parameters. It never follows a redirect (a secret goes only to the route's origin), never sends a
plain-HTTP key through a proxy, reads at most ``MAX_BYTES`` of an answer, and classifies every failure:

=========================================  ===================================================
401, ``AccessDenied``                      ``authentication`` (the route forgets what it knew)
403 ``AccessError``                        ``access_denied`` on that model and method only
404 for the probe, or a page that is not   ``api_unavailable`` (no JSON-2 here, or no database)
Odoo's JSON
404 for a model                            ``unsupported`` (no such model on this server)
a redirect, 422, 500, another 403, an      ``unexpected_response``
answer that is not JSON or is too large
no answer, TLS, timeout, 502, 503, 504     ``network``
=========================================  ===================================================
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
import ssl
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import replace
from urllib.parse import quote, urlsplit

from turbodoo import __version__
from turbodoo.core.capabilities import Evidence, EvidenceKind, ServerIdentity
from turbodoo.core.instances import RouteKind
from turbodoo.core.problems import ErrorCode
from turbodoo.core.versions import parse_version
from turbodoo.services.routes import Adapter, Page, Probe, RouteError, Target, fail, now

MAX_BYTES = 8 << 20  # an answer larger than this is refused, not read
MODEL = re.compile(r"[a-z0-9_]+(\.[a-z0-9_]+)*")
MODEL_FIELDS = ["model", "name", "state", "transient"]
# Window > Odoo models (#36): also the installed modules that own each model (``modules``, computed from
# the XML ids, in Odoo 19 and 20's ir.model and ir.model.fields) and whether it is abstract
CATALOGUE_FIELDS = ["model", "name", "state", "transient", "abstract", "modules"]
FIELD_MODULE_FIELDS = ["name", "modules"]
MODULE_FIELDS = ["name", "shortdesc", "state", "latest_version", "author", "application"]
FIELD_ATTRIBUTES = ["type", "string", "relation", "required", "readonly", "store", "selection"]
# the public methods OQL calls (docs/architecture/oql.md, 4); nothing else goes through ``call``
OQL_METHODS = frozenset({"web_search_read", "search_count", "formatted_read_group", "search", "read", "write",
                         "create", "unlink"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, never followed: the key would go to wherever it points."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(url: str) -> urllib.request.OpenerDirector:
    handlers: list = [_NoRedirect()]
    if urlsplit(url).scheme == "http":
        handlers.append(urllib.request.ProxyHandler({}))  # plain http: never through a proxy
    return urllib.request.build_opener(*handlers)


def _short(text: object, limit: int = 300) -> str:
    line = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    return line if len(line) <= limit else line[: limit - 3] + "..."


def _read(response, limit: int) -> bytes:
    body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError(f"the answer is larger than {limit // (1 << 20)} MiB")
    return body


class Json2Adapter(Adapter):
    kind = RouteKind.JSON2

    def __init__(self, *, max_bytes: int = MAX_BYTES) -> None:
        self.max_bytes = max_bytes

    # ------------------------------------------------------------ one request
    def _request(self, target: Target, path: str, body: Mapping | None = None, *, operation: str,
                 model: str | None = None, method: str | None = None) -> object:
        """``GET`` (no body, no key) or ``POST`` a JSON body with the key; the decoded answer, or RouteError."""
        url = target.route.url + path
        headers = {"Accept": "application/json", "User-Agent": f"turbodoo/{__version__}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Authorization"] = f"bearer {target.secret or ''}"
            if target.instance.database:
                headers["X-Odoo-Database"] = target.instance.database
            data = json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
        where = {"model": model, "method": method} if model else {}
        ref = f"{request.get_method()} {path}"
        try:
            with _opener(url).open(request, timeout=target.timeout) as response:
                raw = _read(response, self.max_bytes)
                status = response.status
        except urllib.error.HTTPError as error:
            raise self._http_error(target, error, ref, operation, where) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ssl.SSLError, ConnectionError) as error:
            reason = getattr(error, "reason", error)
            raise fail(target, ErrorCode.NETWORK, f"{target.route.origin} did not answer: {_short(reason)}",
                       ref=f"{ref} {type(reason).__name__}") from None
        except ValueError as error:
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, str(error), ref=ref, **where) from None
        try:
            return json.loads(raw)
        except ValueError:
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"{path} answered {status} with something that is "
                       "not JSON: is the URL an Odoo server?", ref=f"{ref} {status}", **where) from None

    def _http_error(self, target: Target, error: urllib.error.HTTPError, ref: str, operation: str,
                    where: dict) -> RouteError:
        status = error.code
        ref = f"{ref} {status}"
        try:
            answer = json.loads(_read(error, 1 << 16))
        except Exception:  # noqa: BLE001 - not Odoo's JSON: a proxy, a web page, nothing
            answer = None
        finally:
            error.close()
        name = answer.get("name", "") if isinstance(answer, dict) else ""
        message = _short(answer.get("message")) if isinstance(answer, dict) else ""
        detail = f"{name}: {message}" if name else f"HTTP {status}"
        ref = f"{ref} {name}".strip()
        if 300 <= status < 400:
            location = urlsplit(error.headers.get("Location", ""))
            shown = f"{location.scheme}://{location.netloc}{location.path}" if location.netloc else location.path
            return fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"the server redirects to {shown or '?'}: Turbodoo "
                        "never follows a redirect with a key; set the route's URL to the final address", ref=ref)
        if status == 401 or name.endswith("AccessDenied"):
            return fail(target, ErrorCode.AUTHENTICATION, f"the API key was refused ({detail})", ref=ref)
        if status == 403 and name == "odoo.exceptions.AccessError":
            return fail(target, ErrorCode.ACCESS_DENIED, f"the key's user may not do this ({message})", ref=ref,
                        **where)
        if status == 404 and (operation == "probe" or not name):
            return fail(target, ErrorCode.API_UNAVAILABLE, "no JSON-2 API answered here (HTTP 404): check the URL "
                        "and the database; the API may be absent, or blocked by the hosting plan or a proxy",
                        ref=ref, capability="api.json2")
        if status == 404:
            return fail(target, ErrorCode.UNSUPPORTED, f"not on this server ({message or detail})", ref=ref, **where)
        if status in (502, 503, 504):
            return fail(target, ErrorCode.NETWORK, f"the server or a proxy did not answer (HTTP {status})", ref=ref)
        return fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"the server answered {detail}", ref=ref, **where)

    async def _call(self, target: Target, model: str, method: str, body: Mapping, operation: str) -> object:
        path = f"/json/2/{quote(model, safe='.')}/{quote(method)}"
        return await asyncio.to_thread(self._request, target, path, body, operation=operation, model=model,
                                       method=method)

    # ------------------------------------------------------------ the adapter
    async def probe(self, target: Target) -> Probe:
        answer = await asyncio.to_thread(self._request, target, "/web/version", operation="probe")
        version = parse_version(answer if isinstance(answer, dict) else {})
        if not version.ok:
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, "/web/version did not say which Odoo this is",
                       ref="GET /web/version")
        seen = Evidence(EvidenceKind.PROBED, f"GET /web/version: Odoo {version.value.reported or version.value.series}",
                        "GET /web/version 200", now())
        if version.value.major < 19:
            raise fail(target, ErrorCode.UNSUPPORTED, f"Odoo {version.value.series} has no JSON-2 API (it exists "
                       "from 19): a legacy RPC route is planned for 18", ref="D1", capability="api.json2")
        try:
            context = await self._call(target, "res.users", "context_get", {}, "probe")
        except RouteError as error:  # the version is still worth saying: the server is there
            shown = version.value.reported or version.value.series
            raise RouteError(replace(error.problem, message=f"{error.problem.message} (the server is Odoo {shown})"),
                             error.evidence) from None
        uid = context.get("uid") if isinstance(context, dict) else None
        if not isinstance(uid, int) or isinstance(uid, bool):
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, "res.users/context_get did not name the key's user",
                       ref="POST /json/2/res.users/context_get")
        database = target.instance.database  # the header's database, or none: see the module's notes
        who = Evidence(EvidenceKind.PROBED, f"the API key acts as user {uid}"
                       + (f" on database {database}" if database else ""),
                       "POST /json/2/res.users/context_get 200", now())
        return Probe(ServerIdentity(version.value, database, uid), (seen, who))

    async def _page(self, target: Target, model: str, fields: list[str], order: str, offset: int,
                    limit: int, operation: str, domain: list | None = None) -> Page:
        domain = domain or []
        total = await self._call(target, model, "search_count", {"domain": domain}, operation)
        rows = await self._call(target, model, "search_read", {"domain": domain, "fields": fields, "offset": offset,
                                                              "limit": limit, "order": order}, operation)
        if not isinstance(total, int) or not isinstance(rows, list):
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"{model}: the answer is not a list of records",
                       model=model, method="search_read")
        items = tuple({k: row.get(k) for k in fields} for row in rows if isinstance(row, dict))
        return Page(items, offset, limit, total)

    async def models(self, target: Target, offset: int, limit: int) -> Page:
        return await self._page(target, "ir.model", MODEL_FIELDS, "model", offset, limit, "instances.models")

    async def catalogue(self, target: Target, offset: int, limit: int) -> Page:
        return await self._page(target, "ir.model", CATALOGUE_FIELDS, "model", offset, limit, "models.live")

    async def field_modules(self, target: Target, model: str, offset: int, limit: int) -> Page:
        if not MODEL.fullmatch(model):
            raise fail(target, ErrorCode.UNSUPPORTED, f"{model!r} is not a model name (res.partner)", model=model,
                       method="search_read")
        return await self._page(target, "ir.model.fields", FIELD_MODULE_FIELDS, "name", offset, limit,
                                "models.live.field_modules", [["model", "=", model]])

    async def modules(self, target: Target, offset: int, limit: int) -> Page:
        return await self._page(target, "ir.module.module", MODULE_FIELDS, "name", offset, limit,
                                "instances.modules")

    async def call(self, target: Target, model: str, method: str, params: Mapping[str, object],
                   operation: str) -> object:
        if not MODEL.fullmatch(model):
            raise fail(target, ErrorCode.UNSUPPORTED, f"{model!r} is not a model name (res.partner)", model=model,
                       method=method)
        if method not in OQL_METHODS:
            raise fail(target, ErrorCode.UNSUPPORTED, f"Turbodoo does not call {method} through OQL", model=model,
                       method=method)
        return await self._call(target, model, method, params, operation)

    async def fields(self, target: Target, model: str, offset: int, limit: int) -> Page:
        if not MODEL.fullmatch(model):
            raise fail(target, ErrorCode.UNSUPPORTED, f"{model!r} is not a model name (res.partner)", model=model,
                       method="fields_get")
        answer = await self._call(target, model, "fields_get", {"attributes": FIELD_ATTRIBUTES},
                                  "instances.fields")
        if not isinstance(answer, dict):
            raise fail(target, ErrorCode.UNEXPECTED_RESPONSE, f"{model}: fields_get did not answer a mapping",
                       model=model, method="fields_get")
        rows = [{"name": name, **{k: spec.get(k) for k in FIELD_ATTRIBUTES}}
                for name, spec in sorted(answer.items()) if isinstance(spec, dict)]
        return Page(tuple(rows[offset:offset + limit]), offset, limit, len(rows))
