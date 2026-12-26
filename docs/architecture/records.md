# Records: inspecting, finding and editing one record

Status: **proposed**. This is step 0 of section 13: what Odoo's JSON-2 API really offers for this work, checked on
Odoo Community 19 and 20 (section 4), and the design that follows from it. It implements nothing.

## 1. Purpose

Turbodoo already answers two kinds of questions about an Odoo database:

- **What the code defines**: the Model Explorer reads models, fields and extensions from the addons, and compares
  them with a running instance (read-only).
- **What the data says, as a set**: OQL queries records and changes them in bulk, each change previewed and
  confirmed (oql.md).

It has nothing yet for **one record**: find it, see all of it, follow its relations, look at its metadata, and,
later, correct a field the way Odoo would. Developers and administrators do this every day in the browser, with
the developer mode on: "View metadata", "View fields", an edit, a look at what an onchange did.

**Records** is that third part. Turbodoo stays a workbench for working *on* Odoo (development, administration,
integration, migration). The web client remains the place to run the business.

## 2. Goals and non-goals

Goals:

- A **Record Inspector**: one record of one instance, every field with its technical name, label, type and value,
  its identity (instance, route, database, user, company), its XML id and its create and write metadata.
- **Navigation**: many2one to the related record, one2many and many2many to a paged table, back and forward; from
  the record to its model in the Model Explorer and to the field's definition in the addons when it is known.
- **Finding records** without writing OQL, while keeping OQL as the only query engine (section 9).
- Later, **editing one record with Odoo's own semantics**: defaults, onchange previews, required, readonly and
  invisible from the view, then a confirmed save (section 10).

Non-goals:

- No parity with Odoo's web client: no form layout, business widgets, application menus, kanban, calendar,
  pivot, chatter, barcode scanning, printing, or workflow buttons (confirm an order, post an invoice).
- No second route type: **JSON-2 stays the route** for records, as for OQL. No web session, no cookie login, no
  automatic fallback to another API. No SQL, no `sudo`, no shell route for records.
- No universal Undo. A value can be written back; the effects of an ORM write (computed fields, mail, sequences,
  stock moves, other modules' overrides) cannot (section 10.4).
- No new shared package with other projects, and no component pushed into TurboFrame without a demonstrated need
  (section 12).

## 3. Three tools, one instance

| | Model Explorer | OQL | Record Inspector |
|---|---|---|---|
| Question | What is this model? | Which records, how many; change them all | What is this record? |
| Unit | model, field, extension | a set of records | one record |
| Source | addons (source) and instance (live) | instance | instance, and the addons for "go to definition" |
| Writes | never | `UPDATE`, `INSERT`, `DELETE`, confirmed | later: one record, confirmed (section 10) |

The three meet in both directions:

- an OQL row, a model in the Model Explorer (with an id), or `model,id` typed in a picker opens the **Inspector**;
- the Inspector opens its **model** in the Model Explorer, a **field's definition** in the editor, and a one2many or
  many2many as an **OQL query** (`SELECT ... FROM comodel WHERE inverse = id`) or a paged table;
- the search of step 2 produces OQL, which the user can see, save and run (section 9).

## 4. What JSON-2 offers

### 4.1 How it was checked

`docs/architecture/examples/records-probe/` reproduces the check:

- `run.sh` makes a **throwaway database** (`turbodoo_r0_<version>`: the `base` module and the modules Odoo installs
  with it), seeds it, starts Odoo with one process on 127.0.0.1, runs the probe, stops Odoo and **drops the
  database and its files**. It refuses to start if a database of that name exists.
- `seed.py` creates only synthetic data:
  - a second company, `R0 Company B`;
  - three users: `r0_user` (internal, company A only), `r0_multi` (internal, companies A and B) and `r0_admin`
    (internal and Settings);
  - partners named `R0 Synthetic ...`: a parent with an address and 61 contacts, and a partner of company B;
  - one API key with scope `rpc` per user, plus one global key (scope NULL) for `r0_user`.
- `probe.py` (standard library only) calls `POST /json/2/<model>/<method>` with each user's key. It writes one JSON
  line per call: the case, the user, the status, the outcome, and a summary of the answer's *shape*. It never
  writes keys, tracebacks or field values. Its only writes touch `R0 Synthetic ...` records, and it deletes the
  record it creates.
- `results-19.jsonl` and `results-20.jsonl` are the runs of 26 December 2026. `versions-<v>.txt` gives Python
  3.14.4 and the Odoo commits: 19.0 `8da213dc`, 20.0 `4b500e8e`. Both are Community.

Every call below was made for real, on both versions, unless the table says otherwise.

### 4.2 The matrix

`r0_user` is an internal user with Odoo's default rights. In `base` alone that means reading partners but not
writing them.

| Method | Parameters (JSON body) | Odoo 19 | Odoo 20 | Use in Records |
|---|---|---|---|---|
| `fields_get` | `attributes` | 200: 73 fields of `res.partner`, with `string`, `type`, `relation`, `required`, `readonly`, `store` | 200, same | field metadata: the Inspector's rows |
| `get_views` | `views: [[false, "form"], ...]`, `options` | 200: arch and fields per view; also for a model without a view of its own (Odoo generates one) | 200, same | which fields the form shows; modifiers for editing (section 10) |
| `web_search_read` | `domain`, `specification`, `offset`, `limit`, `order`, `count_limit` | 200: `{length, records}`; `length` stops at `count_limit` (20 of 62) | 200, same | search pages (step 2) |
| `web_read` | `ids`, `specification` | 200. A one2many with `limit: 10` returns **all 61 ids**: the first 10 with fields, the rest as `{"id": n}`. `child_ids: {}` returns ids only | 200, same | the record; relations by ids, then pages |
| `web_read`, binary | `context: {"bin_size": true}` | 200: a **size text** (`avatar_128`); `false` when empty | 200: a **dict** `{filename, size, checksum}` | never the bytes, the size only |
| `search_count`, `name_search` | `domain` / `name`, `limit` | 200 | 200 | counts, the picker |
| `get_metadata` | `ids` | 200: `create_uid`, `create_date`, `write_uid`, `write_date`, `xmlid`, `xmlids`, `noupdate` | 200, same | the metadata block |
| `get_external_id` | `ids` | 200: `{"<id>": "base.main_company"}`; `""` for a record without one | 200, same | the XML id |
| `has_access` | `ids`, `operation` | 200: `false` for `r0_user` writing a partner or a country | 200, same | tell before editing that a save will be refused |
| `default_get` | `fields` | 200, even for `r0_user`, who may not create partners | 200, same | defaults of a new record (step 5) |
| `onchange` | `ids` (or none), `values`, `field_names`, `fields_spec` | `r0_user`: **403**, "not allowed to create / modify". `r0_admin`: 200, and `parent_id` brings `street`, `city`, `zip`, `country_id`. Nothing saved, nothing created (checked) | 200 / 403 the same; the refusal on an existing record comes from a record rule | preview of derived values (section 10) |
| `web_save` | `ids` (or none), `vals`, `specification` | `r0_user`: 403. `r0_admin`: 200, with the record read back; a second save **overwrites the first** (no conflict check); create, then `unlink`: 200 | the same; `r0_user`'s refusal comes from a record rule | the save (section 10) |
| any write that breaks a constraint | | **422** `ValidationError` ("Contacts require a name") | the same | Odoo's message, shown as it is |

Refusals and errors, the same on both versions unless stated:

| Case | Answer |
|---|---|
| no key | 401 `Unauthorized`, "use an API Key with a Bearer Authorization header" |
| wrong key | 401 "Invalid apikey" |
| **global key (scope NULL)** | **19: 200. 20: 401 "Invalid apikey"** |
| model without read access (`ir.config_parameter`) | 403 `AccessError` |
| record of another company (record rule) | 403 `AccessError` |
| `allowed_company_ids` with a company the user does not have | 403 "Access to unauthorized or invalid companies" |
| `r0_multi` reading a company-B partner **without** `allowed_company_ids` | **200**: by default a JSON-2 call works in all of the user's companies |
| private method (`_compute_display_name`) or `@api.private` method (`check_access`) | 403 "Private methods ... cannot be called remotely" |
| no such method, or no such model | 404 `NotFound` |
| `@api.model` method called with `ids` | 422 "cannot call ... with ids" |
| unknown parameter | 422 "got an unexpected keyword argument" |

Every error body carries `debug`, a server traceback. Turbodoo already never reads it (`services/json2.py`), and
Records keeps that rule.

### 4.3 What this means

1. **Reading a record needs no new route and no session.** `fields_get`, `web_read`, `get_metadata`,
   `get_external_id`, `has_access`, `web_search_read` and `name_search` work with an API key on 19 and 20, under
   the key user's rights. The Inspector is feasible as designed.
2. **`onchange` is not a read.** Odoo checks create or write rights before it runs, even though nothing is saved.
   It belongs to editing (section 10), and it is offered only where a save could follow.
3. **There is no compare-and-write.** `web_save` and `write` overwrite whatever is there: nothing in JSON-2 rejects
   a change because the record moved since it was read. Only a deleted record fails (`MissingError`). This
   contradicts oql.md 6.3, which says that a record that *changed* in between makes Odoo refuse the request. The
   safety step (section 13, step 3) corrects that sentence and decides what Turbodoo checks itself.
4. **Companies must be explicit.** Without `allowed_company_ids`, a call sees every company of the key's user.
   The browser, by contrast, uses the companies ticked in its switcher. The Inspector shows the company context of
   each read and lets the user narrow it.
5. **Refusals carry no stable reason.** The same denied write gives an access-rights message on 19 and a
   record-rule message on 20. Turbodoo classifies by status and exception name, never by message text, and shows
   Odoo's message as it is.
6. **Two version differences** need code: the binary size format (text on 19, a dict on 20), and the key scope
   (4.4).

### 4.4 API keys on Odoo 20

On 20, JSON-2 accepts only keys whose scope is exactly `rpc`. The query that checks a key has `scope = 'rpc'`,
where 19 had `scope IS NULL OR scope = 'rpc'`. Keys made in Odoo 20's own dialog get `rpc` by default, so new keys
work. A global key, made on 19 or by code, is refused with "Invalid apikey".

Not checked: what an upgrade from 19 to 20 does with existing global keys. Turbodoo's route check reports
`authentication` either way. The manual's page on keys should tell 20 users to make a key with the RPC scope.

### 4.5 Not covered by this check

- **Odoo 18.** It has no JSON-2. Records follows OQL: JSON-2 routes only, Odoo 19 and later.
- **Enterprise, other modules, other models.** Only `base` was installed, and only `res.partner`, `res.company`,
  `res.country` and `ir.config_parameter` were called. Heavier forms (orders with lines, accounting) will show
  more onchange and x2many behaviour; step 4 tests one with lines.
- **Timing and volume.** The calls were small. Large records and wide relations are bounded by design
  (section 7), not measured here.
- **Concurrency**, beyond "the last write wins". The safety step (section 13) tests it.

## 5. The route contract

Records adds no route kind and no setting.

- **Reads** run on a JSON-2 route whose `api.json2` capability is established: the route the Model Explorer and
  OQL already use. A record read is a read. The existing gate allows it, and refusals are recorded per
  `(model, method)` as today.
- **Writes** (section 10) need what OQL writes need: `"writes": true` on the route, the `CONFIRM` decision, a
  preview accepted for exactly that change, and the journal (oql.md 6.1, 6.2). `onchange` and `default_get` count
  as part of an edit: they run only on a route that allows writes.
- The JSON-2 adapter keeps an **allow-list of methods per use**, as `OQL_METHODS` does today. Records adds its own
  list instead of widening OQL's:
  - reading: `fields_get`, `get_views`, `web_read`, `web_search_read`, `search_count`, `name_search`,
    `get_metadata`, `get_external_id`, `has_access`;
  - editing, later: `default_get`, `onchange`, `web_save`, and `unlink` only where step 5 decides it.
- Errors map onto the existing codes (`core/problems.py`):
  - 401 → `authentication`;
  - 403 → `access_denied` for that model and method;
  - 404 → `unsupported`;
  - 422 → a refused call, with Odoo's message shown;
  - no answer or a timeout → `network`.

  Nothing new is invented for records.

## 6. Layers

| Layer | Module (proposed) | What |
|---|---|---|
| core | `turbodoo.core.records` | pure: `specification`s built from field metadata; a typed value model (many2one, x2many ids, binary size, selection, dates); the record's identity and state. No I/O. |
| core | `turbodoo.core.viewexpr` (step 4) | a restricted evaluator of view expressions (`readonly`, `required`, `invisible`, domains, contexts); section 11 |
| services | `turbodoo.services.records` | a `RecordSession`, like `OqlSession`, on one instance and route: `fields`, `read`, `relation_page`, `metadata`, `search`; later `defaults`, `onchange` and `save`, through the gate |
| services | `turbodoo.services.json2` | the Records allow-list beside OQL's; the binary sizes of 19 and 20 normalized |
| CLI | `turbodoo record` | `turbodoo record show INSTANCE MODEL ID [--json]`: metadata and values, read-only, for scripts and tests |
| TUI | `turbodoo.tui.records` | the Inspector window: fields in a `RecordTable`, relations in a second table or a `RecordTree`, history, the actions of section 3 |
| web | the same TUI, through TurboFrame's web mode | nothing specific |

The CLI and the TUI share the service. The TUI never calls the adapter directly.

## 7. Loading: what is read, and when

A record can hold hundreds of fields, wide relations and large binaries. The Inspector reads in layers:

1. **Metadata**, once per model and instance: `fields_get` with `string`, `type`, `relation`, `required`,
   `readonly`, `store` and `groups`, cached like OQL's fields.
2. **Values** of the record's **stored** fields plus `display_name`, in one `web_read`:
   - many2one as `{id, display_name}`;
   - one2many and many2many as **ids only** (`field: {}`), so their length is the count;
   - binary as a size, with `bin_size` (never the bytes);
   - `text` and `html` cut to a preview, with the full value on demand.
3. **Non-stored computed fields** on demand, one field or a few at a time. They can be costly and they can fail;
   a failed one is marked and does not spoil the rest.
4. **Relations** on demand, a page at a time: the comodel's `web_search_read` with `[("id", "in", page_of_ids)]`,
   or the inverse field when there is one. A page has 40 rows.

Limits:
- one record per Inspector window;
- at most 200 fields in the first read, the rest on demand;
- relation pages of 40 rows;
- the adapter's `MAX_BYTES` per answer.

Values fetched for display are never logged.

## 8. A record's lifecycle

- **Identity**: `(instance, route, database, key user id, model, id, company context)`. Two instances never share
  a window or a cache. The window's title and status line show the identity, as the OQL console's do.
- **States**:
  - *loading*;
  - *loaded*, with the time of the read and its `write_date`;
  - *missing*: 404 or `MissingError`, deleted since;
  - *denied*: 403, on the record, a field or the model;
  - *failed*: the network, or an unexpected answer.
- **Reload** (F5) reads again. When `write_date` changed, the window says that the record changed since.
  `write_date` is a hint, not a lock (4.3, point 3).
- **History**: back and forward over the records opened in the window, each with its own state.

## 9. Read-only: steps 1 and 2

Step 1, the **Inspector**:

- rows of *technical name, label, type, value*, grouped as stored, computed and relations, filterable by name;
- the identity block, and the metadata block (`get_metadata`, `get_external_id`);
- Enter on a many2one opens it; Enter on an x2many opens its page; Alt+Left goes back;
- "Open in browser" when the instance's web URL is known and its identity matches;
- "Go to definition" when a field's module and file are known (the Model Explorer already maps them);
- "As OQL": the record, or a relation, written as a `SELECT` in a new `.oql` window;
- **no mutating call**. `has_access(write)` only decides whether the window will offer to edit, later.

Step 2, **finding records**, has no engine of its own:

- choose an instance and a model, then type a text: `name_search` gives a quick pick; otherwise an OQL query is
  built from the chosen fields and filters, run by the OQL service and shown in its `RecordTable`;
- the OQL text is always visible, and it can be saved;
- when a search cannot be written in OQL (for example a `name_search` override that searches other fields), the
  window says so, instead of pretending to give the same result.

## 10. Editing one record: later steps, bounded now

This section fixes the boundaries. Its details are designed again before step 4 starts.

### 10.1 What editing means here

One record, field by field, with Odoo's semantics:
- the value types of `fields_get`;
- the modifiers of the form view (`get_views`), evaluated by the restricted evaluator (section 11);
- an `onchange` after each change, to show what it derives;
- then **one confirmed `web_save`**.

OQL's `UPDATE` stays the tool for sets, and it does not run onchange.

### 10.2 Safe by default

- An expression the evaluator cannot decide **fails closed**: the field is shown read-only, with the reason. A
  field is never enabled on a guess.
- No buttons, server actions or arbitrary methods, only the methods of the editing allow-list.
- The confirmation shows the target (as OQL's does), each field's old and new value, and the values `onchange`
  derived. It also says that a save can have other effects the preview does not show.
- Cancel is the default. A route without `"writes": true` never shows the editor.

### 10.3 Conflicts and unknown results

JSON-2 offers no compare-and-write (4.3). Before saving, Turbodoo can read `write_date` again and refuse if it
changed, but a change can still slip in between that read and the save. The safety step decides this, together
with OQL:

- a **stale preview** is refused, and a preview is never reused;
- a result is either **confirmed**, **refused** (nothing written) or **unknown** (no answer after the request was
  sent, so the save may have happened);
- an unknown result is **never retried automatically**. The journal keeps it as unknown, and the window offers to
  read the record again.

### 10.4 The journal, and what cannot be undone

Saves go into OQL's journal, as the same kind of entry: target, time, ids, old and new values. From an entry,
Turbodoo can write the old values back as a new change, previewed and confirmed like any other. That restores
values, not effects: computed fields, mail, sequences and other modules' overrides that ran on save stay done, and
the window says so.

Creating records and editing one2many or many2many lines come after single-record editing.

## 11. What comes from odoo-terminal

[odoo-terminal](https://github.com/mgielissen/odoo-terminal) (MIT, Mario Gielissen) is a very recent, curses-based
alternative Odoo client for the terminal, for Odoo Community 18 to 20. At commit
`6a0ccbd4991f7062e78e3e20d7390752543ad668`, its useful part is the technique:
- views and field metadata from `get_views`;
- values through `web_read` with a specification;
- `onchange` after each change, then `web_save`;
- x2many commands.

It reaches Odoo through the web client's session (cookie login), which Turbodoo does not use. The review was
static: none of its code was run.

| File | What it holds | Decision |
|---|---|---|
| `odooterm/expr.py` (400 lines, standard library only; tests in `tests/test_expr.py`) | evaluates the Python expressions of views, domains and contexts by walking the syntax tree: no `eval`, an allow-list of names, attributes and calls. Its tests try `__import__`, dunder access, lambdas, comprehensions and `9**9**9`. | **Candidate**, adapted, for step 4. Strict mode by default: an unknown name is an error, and an undecided modifier makes the field read-only. (The original's lenient default turns an unknown name into `False`, which can leave a field editable.) Its `today` uses the machine's date; Turbodoo needs the user's time zone. |
| `odooterm/record.py` (552 lines) | a record's values and changes, the `onchange` and `web_save` payloads, x2many command lists | **Reference**, not copied: it is tied to its session class (`rpc.Session`) and to Dutch translation keys. Its payload shapes are worth matching in tests; step 4 writes Turbodoo's own, on `RecordSession`. |
| `odooterm/arch.py` (797 lines) | parses view XML, collects fields, builds specifications, lays out forms for curses | **Only the field collection** is a candidate (step 4). The layout and the module-specific lists (`WEB_BUTTONS`, `REPLACE_COLUMN`, `SKIP_WIDGETS`) stay out. |
| `odooterm/values.py` (429 lines) | displays and parses values in the user's language (dates, numbers, money) | **Later**, if the Inspector needs the user's formats. Step 1 shows raw values and Odoo's `display_name`. |
| `odooterm/rpc.py`, `odooterm/ui/` | session login, TOTP through the login page, `/web/dataset/*`, `/web/action/*`; the curses UI | **Not taken.** They go against the route contract and the toolkit. |

Anything copied follows reuse-study.md 6.2:
- the original MIT notice and copyright in the file's header, with the source file and commit;
- a row in docs/third-party.md;
- the notice in `turbodoo about --licenses`;
- characterization tests along with the code.

Turbodoo's licence stays GPL-3.0-or-later.

## 12. TurboFrame

Step 1 needs nothing new: `RecordTable`, `RecordTree`, windows, filters and the web mode are all in v0.7.0.

One TurboFrame fix is pending. It affects any window that builds a `RecordTable` while the app runs: the table's
`loading` property hides Textual's reactive of the same name. Turbodoo works around it with one line in
`tui/oql_console.py`.

A generic "property grid" (rows of name and value, edited in place) would be proposed to TurboFrame only if step 4
shows that a `RecordTable` with an editor cannot do the job.

## 13. Steps

One pull request each. A step starts when the one before is merged and accepted.

0. **This design and its evidence** (section 4).
1. **The Record Inspector, read-only** (section 9): the service, the CLI's `record show`, the TUI window,
   navigation, metadata, "As OQL", "Open in browser", "Go to definition". No mutating call.
2. **Finding records** through OQL, and navigation between the Model Explorer, the OQL console and the Inspector.
3. **Safety of changes, shared with OQL**. It comes before any editor:
   - stale previews and the conflict policy (10.3);
   - confirmed, refused and unknown results, with no automatic retries;
   - the journal's privacy and retention;
   - the correction of oql.md 6.3.
4. **Editing one record**: the restricted evaluator, `onchange` previews, a confirmed `web_save`, the journal.
5. **New records and x2many lines**, after step 4.
6. **Technical export and import**: optional, decided after step 5.

## 14. Tests

| Level | What |
|---|---|
| Unit | specifications from metadata; value types, including the binary sizes of 19 and 20; identity and states; for step 4, the evaluator's allow-list and its fail-closed results |
| Service | FakeOdoo extended with `fields_get`, `web_read`, `get_metadata`, `get_external_id` and `has_access`: a record read in layers; relation pages; 403 for a model, a record and a company; 404 for a deleted record; no mutating call in step 1 (asserted on the fake's log) |
| Pilot | open a record from an OQL row, follow a many2one and come back, page a one2many, show a denied field, show two instances side by side without mixing them |
| Integration (by hand) | the probe of section 4, on throwaway databases, before a step that adds a method. Never on a real database. |

The full suites run in CI. Locally, only what a step changes, one job at a time.

## 15. Open decisions

| | Question | Proposal |
|---|---|---|
| Company context | read with all of the key user's companies (JSON-2's default), or only the user's current company? | the current company, as the browser does by default, with a switch in the window |
| Non-stored fields | read them in the first load, or on demand? | on demand (section 7) |
| `onchange` without write rights | offer a "what would change" preview to users who cannot save? | no: Odoo refuses it anyway (4.2) |
| Undo of a save | write the old values back as a new confirmed change, as OQL's Undo does? | yes, worded as a value restore, not an undo |
| odoo-terminal's `expr.py` | adapt it (MIT notice kept), or write Turbodoo's own? | adapt it in step 4, strict by default |
| Keys on Odoo 20 | when a key is refused and the server is 20, say why? | yes: the `authentication` error on 20 adds "a key with the RPC scope is needed" |
