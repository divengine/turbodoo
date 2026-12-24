# SPDX-License-Identifier: GPL-3.0-or-later
"""OQL through an instance's JSON-2 route (docs/architecture/oql.md, step 2): queries, previews, changes, journal.

Every call goes through the run's ``Inspector`` (``Inspector.run``), so through the gate of its route
(``InstanceSession.require``): a refusal is recorded on that route only and never moves to another route.

- ``OqlSession``: one instance (and one route, or the instance's first JSON-2 route) for the console and the
  ``.oql`` windows. It reads the API user once (login, time zone, company: the ``Context`` of the functions),
  each model's fields once (``fields_get``), and compiles statements against them.
- Reads: ``rows`` (a page of ``web_search_read`` or ``formatted_read_group``) and ``count``.
- Changes (section 6): ``preview`` counts, searches and reads exactly the records a change touches, refuses past
  ``MAX_CHANGE``, and gives a ``Preview`` with a single-use token. ``apply`` runs the change on the preview's ids
  only, after the journal entry is written, and only with that token (and, for a DELETE, the count typed by the
  user). The route must still be the same user on the same database.
- ``Journal``: one JSON file per change in the user's state folder, never in the workspace; ``undo_text`` writes
  the reverse statement for the user to read, and never runs it.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from turbodoo.core.capabilities import PermissionKey, ServerIdentity
from turbodoo.core.instances import RouteKind
from turbodoo.core.livemodels import LiveField
from turbodoo.core.oql import (MAX_CHANGE, Call, Context, NotLoaded, OqlError, Plan, Statement, compile_statement,
                               literal, parse)
from turbodoo.core.problems import ErrorCode, Outcome, Problem
from turbodoo.core.sessions import Decision, OperationSpec
from turbodoo.services.instances import Inspector
from turbodoo.services.routes import MAX_PAGE

PAGE = 200                 # rows per page of the console's table
JOURNAL_DAYS = 30          # journal entries older than this are removed when Turbodoo starts (section 6.4)
USER_FIELDS = ["login", "tz", "company_id"]


def query_spec(model: str, method: str) -> OperationSpec:
    return OperationSpec("oql.query", routes=(RouteKind.JSON2,), permission=PermissionKey(model, method))


def change_spec(model: str, method: str) -> OperationSpec:
    return OperationSpec("oql.change", routes=(RouteKind.JSON2,), permission=PermissionKey(model, method),
                         mutating=True)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def today_in(now: datetime, tz: str | None) -> tuple[date, str]:
    """Today in the API user's time zone, and the zone used: UTC when the user has none or it is not known here
    (a Python without time zone data)."""
    if tz:
        try:
            from zoneinfo import ZoneInfo
            return now.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz)).date(), tz
        except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, or no tzdata at all (Windows without it)
            pass
    return now.date(), "UTC"


# ------------------------------------------------------------------ results

@dataclass(frozen=True)
class Where:
    """The target of a statement, as every result and confirmation names it (section 9)."""

    instance: str
    route: str
    database: str | None
    version: str
    user_id: int | None
    login: str | None

    def to_dict(self) -> dict[str, object]:
        return {"instance": self.instance, "route": self.route, "database": self.database, "version": self.version,
                "user_id": self.user_id, "login": self.login}


@dataclass(frozen=True)
class Rows:
    plan: Plan
    where: Where
    rows: tuple[Mapping[str, object], ...]
    offset: int
    total: int | None          # records: inside the statement's LIMIT and OFFSET; groups: not known
    more: bool = False         # another page may follow
    calls: tuple[Call, ...] = ()


@dataclass(frozen=True)
class Preview:
    """What a change will do, for the confirmation dialog. ``ids`` are the records it will touch, and the only
    ones: the domain is not evaluated again (section 6.3)."""

    plan: Plan
    where: Where
    identity: ServerIdentity | None
    total: int                                   # records the domain matches (INSERT: rows to create)
    ids: tuple[int, ...] = ()
    records: tuple[Mapping[str, object], ...] = ()   # display_name and, for UPDATE, the old values
    fields: Mapping[str, str] = field(default_factory=dict)  # UPDATE: each field set, and its type
    token: str = ""

    @property
    def count(self) -> int:
        return len(self.plan.rows) if self.plan.kind == "insert" else len(self.ids)


@dataclass(frozen=True)
class Applied:
    preview: Preview
    ids: tuple[int, ...]       # the records changed, deleted or created
    journal: Path | None


# ------------------------------------------------------------------ the session

class OqlSession:
    """OQL on one instance, through one JSON-2 route (``route``, or the instance's first one)."""

    def __init__(self, inspector: Inspector, instance: str, route: str | None = None, *,
                 journal: Journal | None = None, clock: Callable[[], datetime] = utcnow) -> None:
        self.inspector = inspector
        self.instance = instance
        self.route = route
        self.journal = journal
        self.clock = clock
        self._fields: dict[str, Mapping[str, LiveField] | None] = {}
        self._user: Mapping[str, object] | None = None
        self._pending: dict[str, Preview] = {}
        self.zone = "UTC"  # the time zone today() used: the API user's, or UTC when it is not known here

    # -- who and where
    async def _connect(self) -> Outcome[str]:
        """The route the statements run on, connected: its identity is known."""
        session = self.inspector.session(self.instance)
        gate = session.require(query_spec("res.users", "read"), self.route)
        if gate.route is not None and session.route(gate.route).identity is None:
            problem = await self.inspector.probe_route(session, gate.route)
            if problem is not None:
                return Outcome.failure(problem)
        if gate.route is None or (gate.decision is Decision.REFUSE and gate.problem.code in (
                ErrorCode.NO_ROUTE, ErrorCode.UNSUPPORTED, ErrorCode.NOT_TRUSTED, ErrorCode.IDENTITY_MISMATCH)):
            return Outcome.failure(gate.problem)
        self.route = gate.route
        return Outcome.success(gate.route)

    def _identity(self) -> ServerIdentity | None:
        return self.inspector.session(self.instance).route(self.route).identity if self.route else None

    def where(self) -> Where:
        identity = self._identity()
        user = self._user or {}
        login = user.get("login")
        return Where(self.instance, self.route or "?", identity.database if identity else None,
                     (identity.version.reported or identity.version.series) if identity else "?",
                     identity.user_id if identity else None, login if isinstance(login, str) else None)

    async def context(self) -> Outcome[Context]:
        """The functions' values: the API user (read once), the clock now."""
        connected = await self._connect()
        if not connected.ok:
            return Outcome.failure(*connected.problems)
        identity = self._identity()
        if self._user is None and identity is not None and identity.user_id is not None:
            read = await self._send(Call("res.users", "read", {"ids": [identity.user_id], "fields": USER_FIELDS}))
            if not read.ok:
                return Outcome.failure(*read.problems)
            rows = read.value
            self._user = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
        user = self._user or {}
        now = self.clock()
        tz = user.get("tz")
        today, self.zone = today_in(now, tz if isinstance(tz, str) else None)
        company = user.get("company_id")
        company_id = company[0] if isinstance(company, list) and company else company
        return Outcome.success(Context(today, now, identity.user_id if identity else None,
                                       company_id if isinstance(company_id, int) else None))

    # -- calls
    async def _send(self, call: Call, *, confirmed: bool = False) -> Outcome[object]:
        spec = (change_spec if call.method in ("write", "create", "unlink") else query_spec)(call.model, call.method)
        ran = await self.inspector.run(
            self.instance, spec, self.route,
            lambda adapter, target: adapter.call(target, call.model, call.method, call.params, spec.name),
            confirmed=confirmed)
        if not ran.ok:
            return Outcome.failure(*ran.problems)
        return Outcome.success(ran.value.value)

    async def fields(self, model: str) -> Outcome[Mapping[str, LiveField] | None]:
        """One model's fields, read once; None when the instance has no such model."""
        if model in self._fields:
            return Outcome.success(self._fields[model])
        found: dict[str, LiveField] = {}
        offset: int | None = 0
        while offset is not None:
            outcome = await self.inspector.fields(self.instance, model, self.route, offset, MAX_PAGE)
            if not outcome.ok:
                problem = outcome.problems[0]
                if problem.code is ErrorCode.UNSUPPORTED and problem.model == model:
                    self._fields[model] = None
                    return Outcome.success(None)
                return Outcome.failure(problem)
            for row in outcome.value.page.items:
                live = LiveField.from_row(row)
                if live is not None:
                    found[live.name] = live
            offset = outcome.value.page.next_offset
        self._fields[model] = found
        return Outcome.success(found)

    def knows(self, model: str) -> bool:
        """Whether the model's fields were read (its name checked or found missing)."""
        return model in self._fields

    def known(self, model: str) -> Mapping[str, LiveField] | None:
        """The fields read for ``model`` (None: the instance has no such model)."""
        return self._fields[model]

    def statements(self, text: str) -> list[Statement]:
        """The statements of a text; raises ``OqlError``."""
        return parse(text)

    async def plan(self, statement: Statement) -> Outcome[Plan]:
        """The statement checked against the instance's fields; raises ``OqlError`` for what the statement says
        wrong, and fails with a problem for what the server refused."""
        context = await self.context()
        if not context.ok:
            return Outcome.failure(*context.problems)

        def known(model: str) -> Mapping[str, LiveField] | None:
            if model not in self._fields:
                raise NotLoaded(model)
            return self._fields[model]

        for _ in range(64):  # each round reads the fields of one more model the statement names
            try:
                return Outcome.success(compile_statement(statement, known, context.value))
            except NotLoaded as missing:
                read = await self.fields(missing.model)
                if not read.ok:
                    return Outcome.failure(*read.problems)
        raise OqlError("the statement names too many models", statement.start)

    # -- reads
    async def rows(self, plan: Plan, offset: int = 0, limit: int = PAGE) -> Outcome[Rows]:
        """One page of a SELECT's results; an empty page past its LIMIT."""
        if plan.kind == "count":
            counted = await self.count(plan)
            if not counted.ok:
                return Outcome.failure(*counted.problems)
            return Outcome.success(Rows(plan, self.where(), ({"__count": counted.value},), 0, 1, False,
                                        (plan.count(),)))
        call = plan.page(offset, limit)
        if call is None:
            return Outcome.success(Rows(plan, self.where(), (), offset, None))
        answer = await self._send(call)
        if not answer.ok:
            return Outcome.failure(*answer.problems)
        value = answer.value
        if plan.kind == "records":
            if not isinstance(value, dict) or not isinstance(value.get("records"), list):
                return Outcome.failure(self._unexpected(call))
            length = value.get("length")
            total = None
            if isinstance(length, int):
                total = max(0, length - plan.offset)
                total = total if plan.limit is None else min(total, plan.limit)
            rows = tuple(r for r in value["records"] if isinstance(r, dict))
            more = total is not None and offset + len(rows) < total
            return Outcome.success(Rows(plan, self.where(), rows, offset, total, more, (call,)))
        if not isinstance(value, list):
            return Outcome.failure(self._unexpected(call))
        rows = tuple(r for r in value if isinstance(r, dict))
        more = len(rows) >= call.params["limit"] and plan.window(offset + len(rows), 1) is not None
        return Outcome.success(Rows(plan, self.where(), rows, offset, None, more, (call,)))

    async def count(self, plan: Plan) -> Outcome[int]:
        answer = await self._send(plan.count())
        if not answer.ok:
            return Outcome.failure(*answer.problems)
        if not isinstance(answer.value, int) or isinstance(answer.value, bool):
            return Outcome.failure(self._unexpected(plan.count()))
        return Outcome.success(answer.value)

    def _unexpected(self, call: Call) -> Problem:
        return Problem(ErrorCode.UNEXPECTED_RESPONSE, f"{call.model}/{call.method} answered something Turbodoo "
                       "cannot read", instance=self.instance, route=self.route, model=call.model, method=call.method)

    def _refuse(self, code: ErrorCode, message: str, plan: Plan) -> Problem:
        return Problem(code, message, instance=self.instance, route=self.route, model=plan.model,
                       operation="oql.change")

    # -- changes
    async def preview(self, plan: Plan) -> Outcome[Preview]:
        """What the change will touch (section 6.3). Refused before any read when the route may not change
        records, and past ``MAX_CHANGE`` records."""
        if not plan.changes:
            raise ValueError("a SELECT changes nothing")
        method = plan.change().method if plan.kind == "insert" else plan.change([0]).method
        connected = await self._connect()
        if not connected.ok:
            return Outcome.failure(*connected.problems)
        gate = self.inspector.session(self.instance).require(change_spec(plan.model, method), self.route)
        if gate.decision is Decision.REFUSE:
            return Outcome.failure(gate.problem)
        token = secrets.token_hex(16)
        identity = self._identity()
        if plan.kind == "insert":
            preview = Preview(plan, self.where(), identity, len(plan.rows), token=token)
        else:
            total = await self.count(plan)
            if not total.ok:
                return Outcome.failure(*total.problems)
            found = await self._send(plan.search())
            if not found.ok:
                return Outcome.failure(*found.problems)
            ids = tuple(i for i in found.value if isinstance(i, int)) if isinstance(found.value, list) else ()
            if len(ids) > MAX_CHANGE:
                return Outcome.failure(self._refuse(
                    ErrorCode.UNSUPPORTED, f"this change would touch {total.value} records: at most {MAX_CHANGE} "
                    "in one statement; narrow the WHERE or add a LIMIT", plan))
            records: tuple = ()
            if ids:
                read = await self._send(plan.read(ids))
                if not read.ok:
                    return Outcome.failure(*read.problems)
                records = tuple(r for r in read.value if isinstance(r, dict)) if isinstance(read.value, list) else ()
            types = {}
            if plan.kind == "update":
                fields = self._fields.get(plan.model) or {}
                types = {name: (fields[name].type if name in fields else "?") for name in plan.values or {}}
            preview = Preview(plan, self.where(), identity, total.value, ids, records, types, token)
        self._pending[token] = preview
        return Outcome.success(preview)

    async def apply(self, preview: Preview, *, typed_count: int | None = None) -> Outcome[Applied]:
        """The change of an accepted preview, once: on its ids, through its route, as the same user."""
        if self._pending.pop(preview.token, None) is not preview:
            return Outcome.failure(self._refuse(ErrorCode.READ_ONLY, "this preview was already used, or does not "
                                                "come from this session: preview the change again", preview.plan))
        plan = preview.plan
        if plan.kind != "insert" and not preview.ids:
            return Outcome.failure(self._refuse(ErrorCode.READ_ONLY, "no record matches: nothing to change", plan))
        if plan.kind == "delete" and typed_count != len(preview.ids):
            return Outcome.failure(self._refuse(ErrorCode.READ_ONLY, f"type {len(preview.ids)}, the number of "
                                                "records to delete, to confirm", plan))
        if self.route != preview.where.route or self._identity() != preview.identity:
            return Outcome.failure(self._refuse(ErrorCode.IDENTITY_MISMATCH, "the route is not the one of the "
                                                "preview any more (another user or database): preview again", plan))
        call = plan.change(preview.ids)
        entry = self.journal.begin(preview, self.clock()) if self.journal is not None else None
        answer = await self._send(call, confirmed=True)
        if not answer.ok:
            if entry is not None:
                self.journal.finish(entry, "failed", problem=answer.problems[0].message)
            return Outcome.failure(*answer.problems)
        ids = preview.ids
        if plan.kind == "insert":
            value = answer.value
            ids = tuple(i for i in value if isinstance(i, int)) if isinstance(value, list) else \
                ((value,) if isinstance(value, int) else ())
        if entry is not None:
            self.journal.finish(entry, "done", created=list(ids) if plan.kind == "insert" else None)
        return Outcome.success(Applied(preview, ids, entry))


# ------------------------------------------------------------------ the journal

def state_folder(environ: Mapping[str, str] | None = None, platform: str | None = None) -> Path:
    """Turbodoo's state folder: ``$XDG_STATE_HOME/turbodoo`` (``~/.local/state/turbodoo``), or
    ``%LOCALAPPDATA%\\turbodoo`` on Windows."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        base = environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "turbodoo"
    base = environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "turbodoo"


def _write_private(path: Path, data: Mapping[str, object]) -> None:
    """Written whole or not at all, readable by the user only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1, default=str)
    os.replace(temporary, path)


class Journal:
    """One file per change, in ``folder`` (``state_folder() / "oql-journal"``). It holds business data, so it is
    never kept in the workspace, and never a secret: the target, the statement, the ids and the values."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    @classmethod
    def default(cls) -> Journal:
        return cls(state_folder() / "oql-journal")

    def begin(self, preview: Preview, now: datetime) -> Path:
        plan = preview.plan
        stamp = now.strftime("%Y%m%dT%H%M%S")
        path = self.folder / f"{stamp}-{secrets.token_hex(3)}-{plan.kind}.json"
        entry: dict[str, object] = {
            "schema": 1, "time": now.strftime("%Y-%m-%d %H:%M:%S"), "status": "pending", **preview.where.to_dict(),
            "kind": plan.kind, "model": plan.model, "statement": plan.statement.text,
            "functions": [list(f) for f in plan.functions], "ids": list(preview.ids),
        }
        if plan.kind == "update":
            entry.update(values=dict(plan.values or {}), fields=dict(preview.fields), old=list(preview.records))
        elif plan.kind == "delete":
            entry.update(deleted=list(preview.records))
        elif plan.kind == "insert":
            entry.update(rows=[dict(r) for r in plan.rows], created=[])
        _write_private(path, entry)
        return path

    def finish(self, path: Path, status: str, *, created: list[int] | None = None, problem: str | None = None) -> None:
        entry = self.read(path)
        entry["status"] = status
        if created is not None:
            entry["created"] = created
        if problem is not None:
            entry["problem"] = problem
        _write_private(path, entry)

    @staticmethod
    def read(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def entries(self) -> list[Path]:
        """The entries, newest first."""
        if not self.folder.is_dir():
            return []
        return sorted(self.folder.glob("*.json"), reverse=True)

    def undo_file(self, entry: Mapping[str, object], text: str) -> Path:
        """Undo's statements in a file beside the journal (private, never in the workspace), to open and read."""
        name = f"undo-{str(entry.get('time', '')).replace('-', '').replace(':', '').replace(' ', 'T')}.oql"
        path = self.folder / name
        self.folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:  # the same file on every system
            out.write(text)
        return path

    def prune(self, now: datetime, days: int = JOURNAL_DAYS) -> int:
        """Remove the entries older than ``days`` (by the time in their name); how many were removed."""
        limit = (now - timedelta(days=days)).strftime("%Y%m%dT%H%M%S")
        removed = 0
        for path in self.entries():
            if path.name[:15] < limit:
                path.unlink(missing_ok=True)
                removed += 1
        for path in self.folder.glob("undo-*.oql") if self.folder.is_dir() else ():
            if path.name[5:20] < limit:
                path.unlink(missing_ok=True)
        return removed


def _old_value(value: object, kind: str) -> object:
    if isinstance(value, list) and value and isinstance(value[0], int):  # read's many2one: [id, name]
        return value[0]
    if value is False and kind != "boolean":
        return None  # read gives False for an empty field
    return value


def _ids(ids: Iterable[int]) -> str:
    return "(" + ", ".join(str(i) for i in ids) + ")"


def undo_text(entry: Mapping[str, object]) -> str | None:
    """The statements that put back what a journal entry changed, for the user to read and run (with their own
    preview), or None: a DELETE cannot be undone, and a change that did not run has nothing to undo."""
    kind, model = entry.get("kind"), entry.get("model")
    if entry.get("status") != "done" or kind == "delete":
        return None
    head = (f"-- Undo of the {kind} of {entry.get('time')} UTC on {entry.get('instance')} "
            f"({entry.get('route')}, database {entry.get('database')}, user {entry.get('user_id')})\n")
    if kind == "insert":
        created = entry.get("created") or []
        return head + f"DELETE FROM {model} WHERE id IN {_ids(created)};\n" if created else None
    fields = entry.get("fields") or {}
    groups: dict[tuple, list[int]] = {}
    for record in entry.get("old") or []:
        key = tuple((name, _old_value(record.get(name), kind_)) for name, kind_ in fields.items())
        groups.setdefault(key, []).append(record["id"])
    lines = []
    for key, ids in groups.items():
        values = ", ".join(f"{name} = {literal(value)}" for name, value in key)
        lines.append(f"UPDATE {model} SET {values} WHERE id IN {_ids(sorted(ids))};")
    return head + "\n".join(lines) + "\n" if lines else None
