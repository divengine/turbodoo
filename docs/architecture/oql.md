# OQL: queries on an Odoo instance

Status: **accepted** (#66), for 0.4.0, with section 14's decisions. Built in the steps of section 12.

## 1. Purpose

Many everyday questions about an Odoo database are small queries. Which partners in Suriname have no email? How many
draft sale orders does each salesperson have? Which products have an empty internal reference? Today the answer means
a list view with filters and groupings, an Odoo shell, or SQL on the database. SQL needs access to the database, gets
around Odoo's access rights, and knows nothing about computed fields.

**OQL** (Object Query Language) asks these questions in a form close to SQL, and Turbodoo turns them into the ORM
calls Odoo already offers:

```sql
SELECT name, email, country_id.code FROM res.partner WHERE country_id.code = 'SR' AND email IS NULL;

SELECT user_id, COUNT(*) FROM sale.order WHERE state = 'draft' GROUP BY user_id ORDER BY COUNT(*) DESC;
```

The results go into a table that loads one page at a time. Changes go through the same language (`UPDATE`, `INSERT`,
`DELETE`), each confirmed after a preview of exactly what it will change (section 6).

## 2. What it is and is not

- It runs **through the instance's JSON-2 route** (Odoo 19 and later), as the user of its API key. Odoo applies its
  access rights and record rules to every call, as it does for the web client.
- It sends **no SQL**. Every statement becomes calls to public methods of Odoo's models (section 4).
- It is **Turbodoo's own language**. It started as a one-time adapted copy of the parser of `vvm_oql`, an Odoo module
  by the same author, relicensed to GPL-3.0-or-later for Turbodoo. The two now evolve separately. They share no
  package, and Turbodoo never calls `vvm_oql` on a server. `vvm_oql`'s server-side vocabulary, its function registry
  and its `CALL` statement are **not** part of Turbodoo's OQL.
- It does not run on shell routes in 0.4.0. A shell route usually acts as the superuser (targets-and-capabilities.md,
  7.3), so a query there would ignore access rights.
- It is not a report designer and not a data import tool.

## 3. The language

Keywords are case-insensitive. Model and field names are case-sensitive, as in Odoo.

```text
SELECT ( * | item ( ',' item )* )
FROM   model [ alias ]
( JOIN model alias ON parent.field = alias.id )*
[ WHERE condition ] [ GROUP BY field ( ',' field )* ]
[ ORDER BY ( field | aggregate ) [ ASC | DESC ] ( ',' ... )* ]
[ LIMIT n ] [ OFFSET n ]

UPDATE model SET field = value ( ',' field = value )* WHERE condition [ LIMIT n ]
INSERT INTO model ( field, ... ) VALUES ( value, ... ) ( ',' ( value, ... ) )*
DELETE FROM model WHERE condition [ LIMIT n ]

item      := ( path | COUNT(*) | ( COUNT | SUM | AVG | MIN | MAX ) ( path ) ) [ AS name ]
path      := field ( '.' field )*            -- through many2one fields: partner_id.country_id.code
```

- **Conditions** use the operators `=`, `!=`, `<>`, `<`, `<=`, `>`, `>=`, `LIKE`, `ILIKE`, `=LIKE`, `=ILIKE`,
  `NOT LIKE`, `NOT ILIKE`, `IN`, `NOT IN`, `IS NULL`, `IS NOT NULL`, `CHILD_OF` and `PARENT_OF`, combined with
  `AND`, `OR`, `NOT` and parentheses. A bare field means "is set" (`WHERE active`).
- **Values** are strings in single quotes, numbers, `TRUE`, `FALSE`, `NULL`, a list in parentheses, or a function
  call (section 5).
- **JOIN** is a convenience: each join is resolved into a dotted path from the base model, as in vvm_oql. Only joins
  on a many2one field (`ON o.partner_id = p.id`) are accepted.
- **GROUP BY** takes Odoo's date granularities: `create_date:month`, `date_order:week`, and so on.
- A file or a console entry may hold several statements separated by `;`. A comment runs from `--` to the end of the
  line.

Every name is checked against the model's fields (`fields_get`, the same source the shell assistant uses) **before**
anything is sent. A wrong name is an error at its position in the text, with the closest names as suggestions.

## 4. How a statement becomes calls

| Statement | JSON-2 calls (Odoo 19 and 20) |
|---|---|
| `SELECT` without aggregates | `web_search_read(domain, specification, offset, limit, order, count_limit)`. The specification nests the dotted paths: `{"country_id": {"fields": {"code": {}}}}`. |
| `SELECT COUNT(*)` alone | `search_count(domain)` |
| `SELECT` with `GROUP BY` or aggregates | `formatted_read_group(domain, groupby, aggregates, offset=, limit=, order=)` |
| `UPDATE` | `search_count`, then `search` for the ids (the preview), `read` of the old values, then `write(ids, vals)` |
| `INSERT` | `create(vals_list)` |
| `DELETE` | `search_count`, then `search` and `read` (the preview), then `unlink(ids)` |

Checked in the sources of Odoo 19.0 and 20.0:
- `web_search_read` and `formatted_read_group` are public (`@api.readonly`) methods of the `web` module, with the same
  signatures in both versions. `search_count`, `search`, `read`, `write`, `create` and `unlink` are public in both.
- `read_group` is **not** used. Odoo 19 deprecates it, and in Odoo 20 `read_group` is the former private
  `_read_group`, with another result.
- The JSON-2 controller (`/json/2/<model>/<method>`) refuses private methods. It runs each request in **one
  transaction**: a `write` on 200 ids either changes all 200 records or none.

The console reads pages: the table asks for 200 rows at a time (`offset`, `limit`) inside the window that the
statement's own `LIMIT` and `OFFSET` give. Sorting a column in the table changes `order`. The table's filter adds
an `ilike` on its text columns (char, text, html, selection and many2one), any of which may hold the text.

## 5. Functions

A small fixed set of functions that **Turbodoo evaluates**, once per statement, before the domain is built. Their
values are shown in the preview and in the query's details, so the user sees what was sent:

| Function | Value |
|---|---|
| `today()`, `today(n)` | today's date in the API user's time zone (from `context_get`), plus `n` days (`today(-7)`) |
| `now()`, `now(n)` | the current time in UTC, Odoo's storage format, plus `n` hours |
| `uid()` | the id of the API key's user (from the route's identification) |
| `company()` | the id of that user's current company (read once from `res.users`) |

There is no server-side registry and no user-defined function in 0.4.0. An unknown name is an error at its position.

## 6. Changes: UPDATE, INSERT, DELETE

This section **changes Turbodoo's read-only policy** (targets-and-capabilities.md, 9.2 and 13). That policy says a
write needs "an accepted design, a visible plan, the target and database identity, a confirmation and a recovery
plan". This section provides each of them.

### 6.1 Who may write

- Only a **JSON-2 route** whose settings say `"writes": true`. The setting is accepted only on a route of the user's
  own instances (global settings) or in a trusted workspace, as `"interactive": true` is for shell routes.
- Without the setting, `records.write` stays `UNSUPPORTED` with policy evidence ("changes are off for this route"),
  and a change is refused with `read_only` as today.
- Shell routes and source roots stay read-only.
- Odoo decides the rest: the key's user needs the rights to write, create or delete on that model. A refusal is
  recorded on the route as `DENIED` for `(model, write | create | unlink)`, as for reads.

### 6.2 The gate

`OperationSpec(mutating=True)` is no longer refused by default:

1. `READ_ONLY` if the route does not allow writes (6.1).
2. Then the same checks as a read: the route, trust, identity, capabilities.
3. Then the permission:
   - `DENIED` gives `ACCESS_DENIED`;
   - `SUPPORTED` or `UNKNOWN` gives a new decision, **`CONFIRM`**.

A mutating operation is never `ALLOW` or `ATTEMPT`. A service runs a `CONFIRM` operation only with the confirmation
that the user accepted for that preview (6.3). Without it, the call is refused before anything is sent.

### 6.3 The preview and the confirmation

Every change is confirmed **on its own**, even when a file holds several. The confirmation dialog shows:

- **the target**: instance, route, database, server version, and the API key's user (login and id);
- **the statement**, with the functions' values and the resulting domain;
- **how many records** it changes, and a table of them: `display_name`, and for `UPDATE` each field's current value
  beside its new one. Every record is shown when there are 50 or fewer; otherwise the first 50, with the total.
- for `DELETE`, a warning that it cannot be undone (6.4), and the hint to archive instead
  (`UPDATE ... SET active = FALSE`).

The dialog's default button is **Cancel**. A `DELETE` also asks the user to type the number of records.

When it runs, the change applies to **the ids of the preview**: the domain is not evaluated again. A record that
changed or disappeared in between makes Odoo refuse the whole request, and nothing is written.

Limits that keep a change readable and in one transaction:
- `UPDATE` and `DELETE` need a `WHERE`. To change every record, the statement must say so: `WHERE id > 0`.
- At most **1000 records** in one statement. Past that, the preview refuses and asks for a narrower `WHERE` or a
  `LIMIT`.
- `SET` and `VALUES` take plain fields and many2one ids only. One2many and many2many commands are not offered in
  0.4.0.

### 6.4 The journal and undoing a change

Before each change, Turbodoo writes a **journal entry** on the user's machine, in its state folder
(`$XDG_STATE_HOME/turbodoo/oql-journal/`, `%LOCALAPPDATA%\turbodoo\oql-journal\` on Windows). The entry is never kept
in the workspace, because it holds business data that must not reach git. It records:

- the target, the time, the statement and the ids;
- for `UPDATE`, the old values of the fields it sets;
- for `INSERT`, the ids that `create` returned (added after the call);
- for `DELETE`, the values read for the preview, kept for reference.

**Undo** (Instances > OQL journal) writes the reverse statement into a new editor window, and never runs it. The
window's file is kept beside the journal (`undo-<time>.oql`, readable by the user only, removed with the journal's
entries), never in the workspace; its first line names the instance:
- `UPDATE ... SET <old values> WHERE id IN (...)` for an `UPDATE`, one statement per distinct set of old values;
- `DELETE FROM ... WHERE id IN (...)` for an `INSERT`.

That statement goes through the same preview and confirmation as any other change. A `DELETE` cannot be undone. The
values in its journal entry are not a restore: ids, attachments, chatter and related records are gone. Entries older
than 30 days are removed when Turbodoo starts.

### 6.5 What else changes in the documents

When step 2 (section 12) lands, targets-and-capabilities.md changes in 7.1 and 7.2 (`records.write` per route), in 9.2
(step 1 and the new `CONFIRM` decision), in 9.3 (what `read_only` means) and in 13 (the read-only rule becomes this
section's rules).

## 7. Saved queries: `.oql` files

Saved queries are **files** in the workspace, kept in git with the rest of the project. There is no list in the
settings.

- The editor knows `.oql`: syntax colours, errors as one types, and completion of models, fields and paths from the
  instance (the same sources as the shell assistant).
- **Run > Run** (Ctrl+F9) in a `.oql` window runs the statement at the cursor, or the selection, and shows the result
  in the OQL console (section 8).
- The instance is chosen on the first run and remembered for that window. An optional first line names it:
  `-- turbodoo: instance=dev`. It names an instance, never a URL or a credential.
- A file runs its statements in order. A change stops at its confirmation; Cancel stops the rest of the file.

## 8. The OQL console

**Instances > OQL console** opens a window on an instance with two parts:

- at the top, an editor for one or more statements, with the same colours, errors and completion as `.oql` files,
  and a history of the statements run (Up and Down on an empty editor);
- at the bottom, the results in TurboFrame's `RecordTable` (TurboFrame v0.7.0, `turboframe.ui.data`). It loads pages
  as one scrolls, sorts by a click on a column's title (plain stored fields, on the server) and filters as one types
  over it (the text columns hold the text, on the server). A many2one cell shows its name; the table's actions menu
  (Alt+F10) offers a query on that record of the comodel.

Between the editor and the table: the number of records, the time taken and the number of calls, then the target.
The calls themselves are in the actions menu (Calls details).

The table's own cell editing (F2) is **off** in 0.4.0. A change is always a statement with its preview.

Actions on the results:
- **Copy as Python**: the same query as code for the Odoo shell, for example
  `env['res.partner'].search_read([('country_id.code', '=', 'SR')], ['name', 'email'])`. **Send to Odoo shell**
  writes it at the prompt of an open shell window, as the shell assistant does: it writes, never runs.
- **Copy as CSV**: the rows loaded so far, tab-separated, for a spreadsheet.
- **Save as .oql**: the editor's text into a file of the workspace, with the instance on its first line.

## 9. Safety

- Odoo's access rights and record rules apply to every call. Results say "as seen by user N through route R".
- No secret is shown or written: not in a `.oql` file, not in the journal, not in a problem or a log.
- A refusal never moves to another route (targets-and-capabilities.md, 8.5).
- Changes: the rules of section 6, with nothing run without its own confirmation.
- Every result and every confirmation names the instance, the route and the database.

## 10. Web mode

The console and `.oql` windows work in web mode as in the terminal. The confirmation dialog is the same.

## 11. Where the code goes

| Module | What |
|---|---|
| `turbodoo.core.oql` | tokenizer, parser, JOIN resolution, functions, name checking, compilation to calls. Pure, no I/O. |
| `turbodoo.services.oql` | runs the calls through the JSON-2 adapter: pages, previews, changes, the journal |
| `turbodoo.services.json2` | the public methods of section 4, beside the current reads |
| `turbodoo.core.sessions` | the `CONFIRM` decision and the `writes` setting (6.1, 6.2) |
| `turbodoo.tui.oql` | the `.oql` language in the editor: problems, completion, the window's instance |
| `turbodoo.tui.oql_console` | the console, Run > Run, the confirmation dialog, the journal and Undo, the table's actions |

## 12. Steps

One pull request each. A step starts when the one before is merged.

0. **This design.** Done (#66).
1. **The language**: `core.oql`, the functions and the compilation into calls, with unit tests only. Done
   (#68).
2. **Calls and changes**: JSON-2 reads and writes, the gate (`writes`, `CONFIRM`), previews, the journal and Undo,
   tested against FakeOdoo. targets-and-capabilities.md is updated here. Done (#69).
3. **`.oql` in the editor**: colours (SQL's grammar), problems once the keys stop, completion of models, fields
   and paths, and the window's instance (its first line, the one chosen, or the only one). Done (#71).
4. **The OQL console** on `RecordTable`, with Run > Run (Ctrl+F9) in a `.oql` window, which needs the console to
   show its results; the confirmation dialog, Instances > OQL journal with Undo, and the table's actions
   (`turbodoo.tui.oql_console`). TurboFrame v0.7.0 is already pinned (#67). Done (#72).
5. **Documentation and release**: a wiki page with pictures, the settings, the keys, the release notes, and the
   divengine.org page.

## 13. Tests

| Level | What |
|---|---|
| Unit | parsing and errors with positions; JOINs to paths; each operator to its domain; functions with a fixed clock and time zone; each statement to its calls; the 1000-record limit; `WHERE` required |
| Service | FakeOdoo: pages, groups, counts; access refused, recorded on the route; a change refused without `writes`, without confirmation, or on a shell route; the change applies to the preview's ids; the journal entry and Undo's statement; nothing secret in the journal |
| Pilot | the console runs a query and pages; the confirmation's default is Cancel; `DELETE` asks for the count; Run > Run in a `.oql` window; Copy as Python |
| Integration (opt-in) | once, by hand, on a throwaway Odoo 19 database: a query, a group, an `UPDATE` with its Undo, a `DELETE`. Never on a real database. |

The full suites run in CI. Locally, only what a step changes, one job at a time.

## 14. Decisions taken

| | Decision |
|---|---|
| Functions | `today()`, `now()`, `uid()`, `company()`, with the offsets of section 5 |
| Where writes are allowed | `"writes": true` on a JSON-2 route, in global settings or a trusted workspace |
| Records per change | at most 1000 |
| `DELETE` | typed count in the confirmation; no undo |
| Journal | in the user's state folder, kept 30 days |
| Cell editing in the table | off in 0.4.0 |
| Where the console lives | Instances > OQL console; Run > Run (Ctrl+F9) in a `.oql` window |
