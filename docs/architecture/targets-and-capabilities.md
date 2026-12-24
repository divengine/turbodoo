# Workspaces, instances, access routes and capabilities

Status: **proposal for review, second version** (Issue
[#4](https://github.com/divengine/turbodoo/issues/4), PR
[#9](https://github.com/divengine/turbodoo/pull/9)). This document defines
the contract on which these issues build:
- [#10](https://github.com/divengine/turbodoo/issues/10): workspace settings;
- [#11](https://github.com/divengine/turbodoo/issues/11): connection management and credentials;
- [#12](https://github.com/divengine/turbodoo/issues/12): access adapters;
- [#5](https://github.com/divengine/turbodoo/issues/5): local addon scanning;
- [#6](https://github.com/divengine/turbodoo/issues/6): remote read-only metadata.

The PR adds the contract's pure types in `turbodoo.core`, three example
workspaces and synthetic tests (section 14). It connects to nothing, runs
nothing, reads no settings file and stores no credential.

The first version (PR #9 at `5a6939e`) assumed one API URL and one
environment key per profile, and deferred the workspace. The architecture
review of PR #9 (review 6100011236) corrected that:

> Turbodoo is a general Odoo development and operations workbench, not an
> API client with additional features attached.

Section 15 lists what changed, and every incompatibility with the first
version.

It refines [reuse-study.md](reuse-study.md), sections 5, 7.3, 7.5 and 9. When
a detail differs, this document says so.

## 1. Summary

```mermaid
flowchart LR
    subgraph WS["Workspace (a folder the user chose)"]
        SR["SourceRoot<br/>addons/, vendor/oca/web"]
        I["InstanceDef<br/>one deployment, one database"]
        I --> R1["RouteDef: json2"]
        I --> R2["RouteDef: docker_exec"]
        I -. "runs (optional)" .-> SR
    end
    GS["Global settings<br/>(the user's own)"] --> I2["InstanceDef<br/>production"]
    SR --> SS["SourceSession"]
    I --> IS["InstanceSession<br/>(memory only)"]
    IS --> RS1["RouteSession json2<br/>report, identity, generation"]
    IS --> RS2["RouteSession docker_exec<br/>report, identity, generation"]
    O["OperationSpec<br/>(owned by a feature)"] --> G{"require()"}
    IS --> G
    G -->|ALLOW| Run["run on one route"]
    G -->|ATTEMPT| Probe["read-only call is the probe"]
    G -->|CONFIRM| Conf["a change, after its preview is confirmed"]
    G -->|REFUSE| Pr["Problem"]
```

- A **workspace** is a folder the user opens or creates. Its non-secret
  settings live in `<folder>/.turbodoo/settings.json`. The user also has
  **global settings** of their own. A run without a workspace uses the
  global settings only.
- A **source root** is a folder of addon sources. It is a development
  resource, not an Odoo instance.
- An **instance** is one logical Odoo: one deployment and one database. It
  may name the source roots it runs. Neither needs the other.
- A **route** is one way to reach an instance:
  - `json2` or `legacy_rpc`: the HTTP API;
  - `odoo_shell`: `odoo-bin shell` on this machine;
  - `docker_exec`: `odoo shell` inside a container;
  - `ssh`: `odoo-bin shell` on another machine;
  - `postgres`: named so it can be refused, until a separate policy exists.

  An instance may have several routes. Each route has its own credential,
  capabilities, identity on the server and lifecycle. **No route inherits
  anything from another.**
- **Sessions** are in memory only:
  - a `SourceSession` per source root;
  - an `InstanceSession` per open instance, with one `RouteSession` per
    route.

  Commander holds two `InstanceSession`s side by side. There is no global
  active instance, connection or key.
- Each fact is `SUPPORTED`, `UNSUPPORTED`, `UNKNOWN` or `DENIED`, with
  **evidence**, scoped to one source root or one route.
- **`require()`** fails closed and runs an operation on exactly one route.
  If that route refuses, the operation never moves to another one.
- **Versions** are information, not a gate. A route runs what its
  capabilities show it can run, and the result says whether that version
  was tested.

## 2. The facts this rests on

### 2.1 Documented

These statements were checked verbatim against the official 19.0 and 20.0
pages on 2026-11-28. **Level: documented**
([reuse-study.md, 0](reuse-study.md#0-how-to-read-this-document)).

| # | Statement | Pages |
|---|---|---|
| D1 | The JSON-2 API: `POST /json/2/<model>/<method>`, `Authorization: bearer <API key>`, `Content-Type: application/json`, every argument named. | [JSON-2 19.0](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html), [20.0](https://www.odoo.com/documentation/20.0/developer/reference/external_api.html) |
| D2 | `X-Odoo-Database` is optional. It is "required when a single Odoo server hosts multiple databases and the dbfilter wasn't configured to use the Host header". | same |
| D3, D4, D5 | The `db` service was removed in Odoo 20 and Online 19.1. `common` and `object` (`/xmlrpc`, `/xmlrpc/2`, `/jsonrpc`) are deprecated and scheduled for removal in Odoo 22 and Online 21.1. `@route(type='jsonrpc')` controllers are not concerned. | [RPC 20.0](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html) |
| D6 | "All operations are validated against the access rights, record rules and field accesses of the user." | JSON-2 19.0, 20.0 |
| D7 | "Access to data via the external API is only available on Custom Odoo pricing plans. Access to the external API is not available on One App Free or Standard plans." | JSON-2 19.0, 20.0; RPC 20.0 |
| D8 | `GET /web/version` replaces `version()`. Its example answer is `{"version_info": [19, 0, 0, "final", 0, ""], "version": "19.0"}`. | JSON-2 19.0, 20.0 |
| D9 | The user's own ID is read with `res.users/context_get`. "The current user is extracted from the API key." | JSON-2 19.0, 20.0 |
| D10 | An error answer is JSON with `name`, `message`, `arguments`, `context` and `debug` (a traceback). The 401 example is `werkzeug.exceptions.Unauthorized`, "Invalid apikey". | JSON-2 19.0, 20.0 |
| D11 | Every JSON-2 call runs in its own SQL transaction, and calls cannot be chained in one transaction. | JSON-2 19.0, 20.0 |
| D12 | API keys last at most three months, and a key is shown only once. | JSON-2 19.0, 20.0 |

### 2.2 Not documented here: verify on installations first

| # | Question | Why the contract does not depend on the answer | Verified in |
|---|---|---|---|
| U1 | Which HTTP status and `name` an access denial returns | The adapter classifies by status **and** `name`. Anything unrecognised is `UNEXPECTED_RESPONSE`, never a permission. | #6 |
| U2 | What a database without the external API (D7) answers | Classified as `API_UNAVAILABLE`; `api.json2` stays `UNKNOWN` (8.3). | #6 |
| U3 | Whether `/web/version` answers without a key, behind every proxy | `instance info` reports what it gets. | #6 |
| U4 | The version strings of Online intermediate releases (`saas~19.1`?) | `version_info` is preferred; an intermediate release keeps its own series. | #6 |
| U5 | Whether a non-administrator may read `ir.model`, `ir.module.module` or `fields_get` | Permissions are learned per route, model and method (7.3). | #6 |
| U6 | How servers redirect | A secret never crosses origins (5.4). | #6 |
| U7 | Which user a shell route acts as. The assumption is the superuser, with access rights not applied. | The route reports its own `user_id` when it identifies. Nothing is inferred from another route. | #12 |
| U8 | Whether a JSON-2 route can learn which database it opened | When it cannot, the identity's `database` is `None`, and the comparison of routes (8.4) uses what is known. | #6 |
| U9 | The `odoo` command inside the official and common container images | `docker_exec.odoo_bin` defaults to `odoo` and can be set. | #12 |

## 3. Workspace and settings

### 3.1 Where settings live

| Scope | File | Chosen by | Holds |
|---|---|---|---|
| defaults | built in | Turbodoo | `language: "en"` |
| global | `$XDG_CONFIG_HOME/turbodoo/settings.json` (Linux), the platform's equivalent elsewhere (#10) | the user's account | preferences; personal instances; **the list of trusted workspaces** |
| workspace | `<root>/.turbodoo/settings.json` | the user, who opens or creates `<root>` anywhere | the workspace name; preferences; source roots; instances |
| command | options of one command | the user or a script | preference overrides; `--route`; `--credential-env` |

- Turbodoo never assumes the current directory is a workspace. The user
  opens one: the TUI finds it at or above the folder opened, as git finds a
  repository, and `--workspace DIR` names it explicitly (#10, 3.7).
- A run with no workspace works with the global settings only, for example
  to inspect a personal production instance.
- **Choosing where an instance is stored is the user's decision.**
  - An instance in the **workspace** travels with the folder, and may be
    shared with the team, for example in git.
  - An instance in the **global** settings stays private to the user's
    account, for example a production server whose hostname should not be
    committed.

  The Manage Connections dialog (#11) asks which one, each time an instance
  is saved.

### 3.2 Precedence

| What | Rule |
|---|---|
| Preferences | defaults < global < workspace < command: the last value wins, key by key. |
| Instances | **the union** of global and workspace. The same name in both is an **error**, never a merge or a silent choice, because "staging" must not quietly mean another server than the one the user expects. |
| Routes, credentials | belong to their instance. They are never merged across scopes, and never shared between instances. |
| Source roots | only in a workspace, because their paths are relative to its folder. |
| Trust | only in the global settings (3.5). A workspace cannot declare itself trusted. |

`core.workspace.open_workspace(root, workspace, user, overrides)` applies
these rules to settings that were already read.

### 3.3 Schema and validation

- `"schema": 1` is required.
- A higher schema is refused as "written by a newer Turbodoo", and nothing
  else in the file is judged or changed.
- Future versions migrate older schemas forward explicitly. #10 writes the
  migrated file only after the user confirms.
- Unknown keys are errors. A typo such as `instancse` is reported, not
  ignored, and every problem is reported at once.
- A key that names a secret is refused at any depth, with "secrets never go
  in settings", and its value is never echoed. The keys are `api_key`,
  `password`, `token`, `secret`, `passphrase`, `private_key`,
  `identity_file`...

### 3.4 Paths

- Paths are written with `/` on every platform. A `\` is refused.
- A relative path is relative to the workspace root, the folder that
  contains `.turbodoo/`, and it is normalised (`./addons/` becomes
  `addons`).
- `../shared/addons` is allowed, for a monorepo with sibling folders.
- An absolute path (`/opt/odoo/addons`, `C:/odoo/addons`) is accepted, and
  is reported as **not portable**.
- `~` is not expanded. Settings mean the same thing for every user.
- Resolution is lexical (`SourceRoot.resolve`). The core never touches the
  disk; symbolic links and existence checks are #10's work.

### 3.5 Workspace trust

Some routes start a program that the settings name: `odoo_shell`,
`docker_exec` and `ssh`. A workspace cloned from someone else could name any
program, so these routes run only in a **trusted** workspace.
- The user trusts a workspace once, in the TUI (#11). Its root is then added
  to `trusted_workspaces` in their global settings.
- Until then, these routes are refused with `NOT_TRUSTED`.
- HTTP routes still work in an untrusted workspace. Their secret slot
  (5.3) is bound to the endpoint, so a workspace that names another host
  finds no stored secret for it.
- An instance defined in the user's **global** settings is the user's own
  file, not a workspace's: its program-running routes need no workspace
  trust (#11). This closes a gap of the first contract, where such a route
  could never run in a run without a workspace (`Workspace.trusted` is then
  false). `services.instances.Inspector.trusted_for` applies it.

### 3.6 Example

The docker workspace of scenario W2
(`docs/architecture/examples/docker-compose/.turbodoo/settings.json`). It
holds no secret:

```json
{
  "schema": 1,
  "workspace": {"name": "acme-dev"},
  "preferences": {"default_instance": "dev"},
  "sources": {"custom": {"path": "addons"}},
  "instances": {
    "dev": {
      "label": "Odoo 19 in docker compose",
      "database": "acme_dev",
      "sources": ["custom"],
      "routes": [
        {"name": "api", "kind": "json2", "url": "http://localhost:8069",
         "credential": {"provider": "os_store", "account": "admin"}},
        {"name": "shell", "kind": "docker_exec", "compose_file": "docker-compose.yml",
         "service": "odoo", "config": "/etc/odoo/odoo.conf"}
      ]
    }
  }
}
```

The other examples are a source-only workspace (`examples/local-addons`) and
the Commander workspace (`examples/commander`). The Commander example also
has the user's global file (`global-settings.json`), which holds the
production instance and the trusted-workspace list.

### 3.7 The files on disk (#10)

`turbodoo.services.settings` reads and writes the two files; the core only
validates and combines what was read.

| What | Rule |
|---|---|
| Global file | `settings.json` beside the preferences: `$XDG_CONFIG_HOME/turbodoo/`, else `~/.config/turbodoo/`; `%APPDATA%\turbodoo\` on Windows without `XDG_CONFIG_HOME`. A missing file is empty settings. |
| Workspace | the nearest folder at or above the opened folder that holds `.turbodoo/settings.json`, or the folder of `--workspace DIR`. The current directory is never assumed: `turbodoo workspace show` looks from the folder it is given, or the current one, because that is what the command names. |
| Reading | not UTF-8, not JSON (with line and column), a key repeated in one object, larger than 1 MiB: an `invalid_settings` problem that names the file. Then the rules of 3.3. |
| Saving | every change reads the file again, applies the change, checks that the result reads back as the same settings (so a secret or a broken reference is never written), and replaces the file atomically (temporary file, `fsync`, rename; the old file's permissions are kept). |
| Creating | `turbodoo workspace init [DIR]` (or Instances > Workspace > Create) writes the folder's name and the addon folders found in it (the folder itself, or its direct subfolders that hold modules), never over an existing file. |
| Instances | saved in the scope the user chooses; a name the other scope already uses is refused. Moving one between scopes writes the new place first, then removes the old one. |
| Trust | `turbodoo workspace trust [DIR]`, or Instances > Workspace > Trust, adds the folder (absolute, with `/`) to `trusted_workspaces`, after a confirmation in the TUI. A moved or copied workspace is another folder, untrusted again. |

**Schema addition, `python` (workspace only).** Options > Python and Odoo is
saved in the workspace, so the language server and the debugger find the same
interpreter and source next time:

```json
"python": {"interpreter": ".venv", "odoo": "/home/dev/src/odoo", "addons": ["addons", "vendor/oca/web"]}
```

The keys are `interpreter`, `odoo`, `enterprise` and `addons` (a list). They
are paths, with the rules of 3.4: a path inside the workspace is saved
relative to it, so it moves with the folder. The section is refused in global
settings. The command line's `--python`, `--odoo`, `--enterprise` and
`--addons` win for that run. It is an optional key of schema 1: no earlier
file changes meaning, and no release had schema 1 before it.

## 4. Instances and routes

### 4.1 `InstanceDef`

| Setting | Rule |
|---|---|
| name | 1-64 characters: `a-z`, `0-9`, `-`, `_`, unique across global and workspace settings |
| `label` | optional, for people |
| `database` | **the one database every route works on.** Sent as `X-Odoo-Database` by HTTP routes (D2), and passed to the shell with `-d`. Required as soon as the instance has a shell route. |
| `sources` | optional names of the workspace's source roots that this instance runs. It is an association, not a requirement. |
| `routes` | a list, **in the user's order of preference** (8.5). It may be empty, for an instance created in the TUI before its routes. |

A route has no database of its own. The database is bound once, on the
instance, so two routes of one instance cannot silently open two databases.
When routes report what they actually reach, a disagreement is
`IDENTITY_MISMATCH` (8.4).

### 4.2 Route kinds

| `kind` | Settings | Credential providers | Runs a program? | Primary capability |
|---|---|---|---|---|
| `json2` | `url`, `insecure_http`, `writes` (OQL may change records, each change confirmed: oql.md, 6.1) | session, os_store, vault, env | no | `api.json2` |
| `legacy_rpc` | `url`, `insecure_http`; `credential.account` required (a login) | session, os_store, vault, env | no | `api.legacy_rpc` |
| `odoo_shell` | `odoo_bin` (a workspace path), `python` (optional, #12), `config`, `interactive` | system | yes | `odoo.shell` |
| `docker_exec` | `compose_file` and `service`, or `container`; `odoo_bin` (default `odoo`); `config`; `interactive` | system | yes | `odoo.shell` |
| `ssh` | `host`, `user`, `port`, `odoo_bin`, `config`, `interactive` | system (ssh-agent, ssh config) | yes | `odoo.shell` |
| `postgres` | refused: "direct database routes need an accepted database access policy first" | none | none | none |

- The adapters of #12 build each program's arguments as an argument list,
  never as a shell string. No setting takes free-form command text.
- `odoo_shell.python` (added by #12): the interpreter that runs `odoo_bin`.
  `odoo-bin` starts with `#!/usr/bin/env python3`, which is rarely the
  virtual environment Odoo is installed in, so without it the route could not
  run a usual installation. Optional: without it `odoo_bin` runs itself.
- An ssh `host` and `user` are names or addresses (letters, digits, `.`,
  `-`, `_`, `:`), never starting with `-`, so neither can become an ssh
  option such as `-oProxyCommand=...` (#12).
- Turbodoo never stores an ssh password or a private key. The ssh route
  relies on the user's own ssh setup.
- `interactive` (shell routes, default `false`): Instances > Odoo shell may
  open an Odoo shell on a terminal through this route
  ([console.md](console.md), 3). Only an explicit `true` allows it, since the
  user can write to the database from that shell. Without it the route only
  runs Turbodoo's read-only probes. It still needs a trusted workspace, or an
  instance in the user's global settings.
- `RouteDef.endpoint` names where a route goes, for people and for the
  secret slot. Examples: `https://erp.example.com`,
  `compose:docker-compose.yml#odoo`, `ssh://odoo@staging.example.com:2222`.

### 4.3 HTTP transport

The URL is normalised:
- lowercase;
- no default port and no trailing `/`;
- the path prefix is kept;
- a user name, password, query or fragment is refused.

| URL | Accepted |
|---|---|
| `https://...` | yes |
| `http://` to a loopback host (`localhost`, `*.localhost`, `127.0.0.0/8`, `::1`), including a tunnel to one | yes |
| `http://` to anything else: a private address (`192.168.x`, `10.x`), a docker-compose name (`odoo`), a public host | only with `"insecure_http": true` on that route, which records that the user accepts the risk of sending the credential unencrypted |

Being on a private network is not a guarantee of safety. The TUI (#11) shows
the risk before it sets `insecure_http`.

## 5. Credentials

### 5.1 One provider per route, chosen by the user

| Provider | What it means | Interactive | Automation |
|---|---|---|---|
| `session` (default for HTTP) | asked in the interface, without echo; kept in memory for this session only | yes | refused: `CREDENTIAL_UNAVAILABLE` |
| `os_store` | the OS secure store, through the optional extra `turbodoo[keyring]`, under this route's own slot. Insecure backends are refused, with no plaintext fallback. | yes | yes |
| `vault` | a portable encrypted file, unlocked with a passphrase of the user's (5.5) | yes | when unlocked |
| `env` | an environment variable **named explicitly** in `credential.variable`. There is no default name and no global `TURBODOO_API_KEY`. | yes | yes |
| `system` (the only one for shell routes) | the tool authenticates itself: docker permissions, ssh-agent. Turbodoo holds nothing. | yes | yes |

- **There is no fallback chain.** A provider that cannot give the secret is
  a `Problem`, never a reason to try another source.
  - When an `os_store` entry is missing, the TUI may *offer* to ask for the
    secret and store it. That is an explicit user action.
  - Nothing is ever downgraded to plaintext.
- **Automation** uses either a route configured with `env`, or the
  per-command override `--credential-env VAR`. The override applies to one
  command and to HTTP routes only. Nothing reads an environment variable
  that neither the settings nor the command named.
- `core.instances.credential_plan(instance, route, interactive=,
  env_override=)` returns that single choice as a `CredentialPlan`: the
  provider, the slot and the variable. It never returns the secret.

### 5.2 UI first

In normal use, the **Manage Connections** dialog (#11) is where the user
works with instances and routes:
- create, edit, test, select and save instances and their routes;
- choose a provider per route;
- enter a secret once.

The dialog writes the non-secret settings (#10), and the chosen provider
stores the secret. No environment variable and no hand-edited JSON is needed.
A connection backed only by a fake adapter is labelled non-functional until a
real adapter exists (#11).

### 5.3 The secret slot

`secret_slot(route, database)` is
`turbodoo/<kind>/<endpoint>/<database>/<account>`, for example
`turbodoo/json2/https://erp.example.com/acme/readonly-bot`.
- Another endpoint, database or account never finds the secret.
- A copied or malicious workspace that names another host cannot make
  Turbodoo send a stored secret there.
- A moved workspace still finds its secrets, because the slot does not
  depend on the folder.

### 5.4 The secret and the endpoint

- An HTTP secret is sent only to its route's **origin** (`RouteDef.origin`),
  and never across a redirect to another origin (U6).
- A secret never appears in settings, a `Problem`, a report, a log, a test
  fixture or a recording.

### 5.5 The future vault: contract and boundaries (not implemented)

- The vault is one file, in a location the user chooses, encrypted with a
  key derived from a passphrase. The algorithm is chosen in #11, from a
  maintained library, never written by hand.
- Turbodoo never stores the passphrase. A session may keep the vault
  unlocked in memory until it ends, or until the user locks it.
- The vault holds secrets by slot (5.3), and nothing else.
- Losing the passphrase loses the secrets. There is no recovery path that
  would weaken the encryption.
- Until the vault exists, its provider (#11) answers a route set to `vault` with
  `CREDENTIAL_UNAVAILABLE`. It is never silently served by another
  provider.

### 5.6 What #11 implements

- `turbodoo.services.credentials.Secrets` carries out a `CredentialPlan`,
  one per run: `session` secrets in memory, keyed by instance, route and
  slot (two instances on one server never share one); `os_store` through the
  optional `keyring` package, with the `fail`, `null` and `keyrings.alt`
  (plaintext) backends refused; `env` reads only the named variable;
  `vault` answers `credential_unavailable`.
- A refused credential (`authentication`) drops that route's session
  secret, so it is asked again; nothing else is forgotten.
- Every text an adapter returns is redacted of the secrets in use before it
  becomes a `Problem`, evidence, a notification or JSON output.
- Instances > Manage connections lists the instances with their scope, adds,
  edits (including moving between workspace and global settings), removes and
  tests them; each route chooses its provider, and **Secret...** enters a
  session secret or stores one in the OS store. The secret input shows only
  `*`, never joins an input history, and names the instance, route,
  endpoint, database and account. A kind without an adapter, or a stand-in,
  is labelled "not functional".

## 6. Versions and compatibility

`core.versions.support_level` says where a version stands in Turbodoo's
plan. It is shown to the user, and **it never refuses anything**:

| Major | `SupportLevel` | Meaning |
|---|---|---|
| 19, 20 | `initial_target` | the first API targets, to be tested on installations first (#6) |
| 18 | `planned` | the legacy RPC adapter is planned |
| any other | `untested` | nothing is promised, and nothing is refused because of the version |

Whether an operation runs is decided by **the route's capabilities**, as
follows:
- JSON-2 on 18 or older is `UNSUPPORTED` by documentation (D1), so JSON-2
  operations on 18 are refused for that reason.
- JSON-2 on 21 is `UNKNOWN` until probed. It may then run, marked
  untested.
- A shell route on Odoo 17 runs what its probe shows it can run.
- Source analysis (#5) does not depend on any server.

`Gate` carries `support` and `verified`:
- `verified` is true only for the pairs of (route kind, exact series) listed
  in `core.sessions.VERIFIED`, which is **empty**: nothing has been verified
  on an installation yet;
- the interface shows "tested" or "untested" from that flag, and never
  promises compatibility beyond it (reuse-study.md, 5.3).

The version is read from `version_info` first, then from `version`, and the
reported string is kept. An Online intermediate release (`x.1`) keeps its
own series: Online 19.1 already lost the `db` service (D3), and 19.0 did
not.

## 7. Capabilities and permissions

### 7.1 States and evidence

| State | Meaning | Example |
|---|---|---|
| `SUPPORTED` | offered, and the evidence says how we know | `api.json2` after an authenticated call |
| `UNSUPPORTED` | this resource or route cannot do it | `api.json2` on 18 (documented); `records.write` without `"writes": true` (policy) |
| `UNKNOWN` | not established, or inconclusive | `odoo.shell` before the route is probed |
| `DENIED` | offered, but this route's identity may not use it | `search_read` on `ir.model` for a limited API user |

`Evidence` has these fields:
- `kind`: `documented`, `probed`, `configured`, `policy` or `error`;
- `detail`, for people;
- `ref`: `D1`, a request and its status, or an exception name;
- `observed_at`: given by the caller, since the core never reads the clock.

Evidence holds no secret and no traceback.

### 7.2 Scope

Every finding belongs to a **`Scope`**:
- a source root, with its name and path;
- or one route, with its instance, name, kind, endpoint and database.

A report lists only the capabilities of its scope:

| Capability | Source root | `json2` | `legacy_rpc` | shell routes |
|---|---|---|---|---|
| `source.read` | `UNKNOWN` until read (#5) | — | — | — |
| `server.version` | — | `UNKNOWN`, then probed | same | same |
| `api.json2` | — | primary: documented `UNKNOWN` on 19 and later, `UNSUPPORTED` on 18 and earlier (D1) | — | — |
| `api.legacy_rpc` | — | — | primary: `UNKNOWN`, with D5 from 22 | — |
| `odoo.shell` | — | — | — | primary: `UNKNOWN` until a shell opens on the database |
| `records.write` | — | `SUPPORTED` (configured) with `"writes": true`, otherwise `UNSUPPORTED` (policy) | `UNSUPPORTED` (policy) | same |

### 7.3 Permissions belong to a route's identity

A permission is a finding keyed by **(model, Odoo method)** within **one
route**.
- It is learned by trying the operation (U5).
- The JSON-2 route acts as the user of its API key (D9). A shell route acts
  as whoever its shell runs as (U7, probably the superuser, with access
  rights not applied).
- `DENIED` on `(ir.module.module, search_read)` through the API therefore
  says nothing about the shell route. The shell's broader access is never
  used to work around the denial (8.5).
- Record rules filter silently (D6): a permission means "the call is
  allowed", never "the result is complete". Results say "as seen by user N
  through route R".

## 8. Sessions and lifecycle

### 8.1 Generations, per route

```mermaid
stateDiagram-v2
    [*] --> Baseline: route session created
    Baseline --> Identified: the route said which server, database and user (identify)
    Identified --> Probed: primary capability SUPPORTED
    Probed --> Probed: reads record permissions
    Identified --> Baseline: invalidate (new generation)
    Probed --> Baseline: invalidate (new generation)
    Baseline --> [*]: the session ends (nothing is written)
```

Reports are **session-only** and never saved with settings. To invalidate is
to start a new generation of **that route** from its baseline.

| Trigger | Effect |
|---|---|
| `instance info`, or a connection | probe: `identify`, then the primary capability |
| `AUTHENTICATION` through a route | that route is invalidated; its primary capability becomes `UNKNOWN` with the error as evidence. **Other routes are unchanged.** |
| A route reports another identity: version, database or user | that route is invalidated, then records the new identity |
| The user asks to refresh | every route of the instance is invalidated |
| The route's settings or credential are edited (#11) | a new `RouteSession` |
| `ACCESS_DENIED` on (model, method) | that pair becomes `DENIED` on that route only |
| `NETWORK`, `UNEXPECTED_RESPONSE` | nothing changes |

- There is no fixed expiry (review answer Q3). A cached `SUPPORTED`
  permission is still only the latest observation, never a lasting
  authorization.
- Every call through a route can still be refused by the server. The
  refusal is then recorded.

### 8.2 Several sessions at once

- `InstanceSession`s share nothing: no report, no credential and no
  generation. The core has no module-level state.
- Commander (a later feature) opens two of them, which are selected
  independently. Each side passes its own gate, and a failure on one side
  never changes the other. The W3 tests show this.
- The same instance opened twice is two sessions. Whether Commander should
  reuse one is a question for Commander's own design.

### 8.3 What a failure may change

A failure changes only what it shows (`RouteSession.observe`):
- An access error on `(ir.model, search_read)` marks that pair `DENIED`. It
  does not mark the capability, another model or another route.
- `API_UNAVAILABLE` leaves `api.json2` `UNKNOWN`, with error evidence. It is
  not marked `UNSUPPORTED`, because "absent", "blocked by the plan" (D7) and
  "blocked by a proxy" cannot be told apart yet (U2).

### 8.4 One instance, one identity

`InstanceSession.mismatch()` compares the routes that have identified the
server. The instance is refused with `IDENTITY_MISMATCH` in these cases:
- two routes report different versions;
- two routes report different databases;
- a route reports a database other than the instance's `database`.

For example, a compose file whose `odoo` service runs another database is
caught before a shell operation runs on it. `instance info` still runs,
since it is how the user finds out.

### 8.5 Choosing the route

`InstanceSession.require(spec, route=None)` chooses a route as follows:
1. The route the user names (`--route shell`, or the TUI's choice). If it
   cannot run the operation, the refusal is `UNSUPPORTED`; if it does not
   exist, `NO_ROUTE`.
2. Otherwise, **the first route in the instance's order whose kind the
   operation accepts**. If there is none, the refusal is `NO_ROUTE`, and it
   names the kinds that would do.

**A refusal never moves to the next route.** Another route may act as
another user (U7), so falling back from a denied API call to a superuser
shell would widen privileges without the user's knowledge. Using another
route is always an explicit choice.

## 9. Operations, the gate and problems

### 9.1 `OperationSpec`

Each feature declares its operations as data, next to its service:

```python
SCAN_ADDONS   = OperationSpec("development.addons.scan", on=Resource.SOURCE,
                              requires=(Capability.SOURCE_READ,))
INSTANCE_INFO = OperationSpec("instances.info", routes=ALL_ROUTES, probe=True)
LIST_MODELS   = OperationSpec("instances.models", routes=(RouteKind.JSON2,),
                              permission=PermissionKey("ir.model", "search_read"))
LIST_MODULES  = OperationSpec("instances.modules",
                              routes=(RouteKind.JSON2, RouteKind.DOCKER_EXEC,
                                      RouteKind.ODOO_SHELL, RouteKind.SSH),
                              permission=PermissionKey("ir.module.module", "search_read"))
```

Window > Odoo models from an instance (#36, `turbodoo.services.livemodels`) declares its own:
`LIVE_MODELS` (`models.live`, `ir.model` `search_read` with the owning `modules`) and `FIELD_MODULES`
(`models.live.field_modules`, `ir.model.fields` `search_read`, Settings rights in Odoo 19 and 20); a
model's fields go through `list_fields(model)`. When `search_count` on the operation's model is refused,
its `search_read` is recorded as denied too, so the next request is refused by the gate without a call.

### 9.2 `require()`, in order

1. The resource: an instance operation on a source root, or the reverse, is
   `UNSUPPORTED`. A `mutating` operation on a source root is `READ_ONLY`.
2. The route is chosen (8.5): `NO_ROUTE` or `UNSUPPORTED`.
3. A route that runs a program needs a trusted workspace: otherwise
   `NOT_TRUSTED` (3.5).
4. A `mutating` operation (a change to records, oql.md section 6):
   - only on a JSON-2 route whose `records.write` is `SUPPORTED`, that is,
     whose settings say `"writes": true`: otherwise `READ_ONLY`;
   - only for the user's own instances or in a trusted workspace: otherwise
     `NOT_TRUSTED`.
5. Unless the operation is a `probe`, the routes must agree on what the
   instance is: otherwise `IDENTITY_MISMATCH` (8.4).
6. For a `probe`, the result is `ALLOW`. The probe is how identity and
   capabilities are learned.
7. The route must have identified the server: otherwise
   `CAPABILITY_UNKNOWN` ("connect first").
8. The route's primary capability, and each further required one, must be
   `SUPPORTED`:
   - `UNKNOWN` gives `CAPABILITY_UNKNOWN`;
   - `UNSUPPORTED` gives `UNSUPPORTED`;
   - `DENIED` gives `ACCESS_DENIED`.

   The refusal carries the finding's evidence.
9. The permission on that route:
   - `DENIED` gives `ACCESS_DENIED`;
   - for a `mutating` operation, `SUPPORTED` or `UNKNOWN` gives
     **`CONFIRM`**: the change runs only with the confirmation the user gave
     to its preview (oql.md, 6.3), and a past success is never a
     confirmation;
   - otherwise `SUPPORTED` gives `ALLOW`, and `UNKNOWN` gives **`ATTEMPT`**:
     the call is read-only, so it is itself the probe, and its result is
     recorded.

Every `Gate` names its route, its `support` level and `verified`.

### 9.3 `Problem` and `ErrorCode`

A `Problem` has these fields:
- `code` and `message`;
- where it happened: `instance`, `route`, `source`, `setting`, `capability`,
  `model`, `method` and `operation`;
- `evidence`.

It never holds a secret.

| `ErrorCode` | Meaning |
|---|---|
| `invalid_settings` | a settings file, instance or route is wrong; nothing ran |
| `credential_unavailable` | the route's provider gave nothing, or would need a prompt in automation |
| `authentication` | the route refused the credential |
| `access_denied` | authenticated, but this route's identity may not do this |
| `api_unavailable` | no usable API: absent, or blocked by the plan (D7) or a proxy |
| `unsupported` | this resource, route or version cannot do it |
| `capability_unknown` | not established yet: refused, never assumed |
| `no_route` | no configured route of the instance can run the operation |
| `not_trusted` | the route runs a program, and the workspace is not trusted |
| `identity_mismatch` | the routes of one instance disagree on what it is |
| `read_only` | a change on a route or a resource that allows none, or without its confirmation |
| `network` | no answer, a TLS failure, a timeout, or the program did not start |
| `unexpected_response` | an answer Turbodoo cannot interpret |

These values are stable and appear in `--json`. The CLI exits with `1` on
every runtime failure, and the code is in the JSON and on stderr (review
answer Q2).

## 10. Scenarios

All three scenarios are tests in `tests/test_sessions.py` and
`tests/test_workspace.py`, and they use the example files.

### 10.1 W1: a local addons workspace, no Odoo

A developer opens `~/work/acme-addons`, which holds `addons/` and
`vendor/oca/web`.

1. `open_workspace` returns two source roots and no instance. Nothing asks
   for a server.
2. `SourceSession(custom).require(SCAN_ADDONS)` gives `CAPABILITY_UNKNOWN`
   until #5 has read the folder, and `ALLOW` after.
3. An instance operation on a source root is `UNSUPPORTED`. The source
   root's report lists `source.read` only.
4. The workspace can be moved, for example to a USB disk: relative paths
   resolve against the new root.

### 10.2 W2: Odoo 19 in docker compose, through JSON-2 and through the container shell

```mermaid
sequenceDiagram
    actor U as Developer
    participant I as InstanceSession dev
    participant A as route api (json2)
    participant S as route shell (docker_exec)
    U->>I: open dev (workspace trusted)
    I->>A: instance info: /web/version 19.0, context_get uid 2
    I->>S: instance info: odoo shell -d acme_dev, 19.0, uid 1
    U->>I: list modules
    I-->>U: ATTEMPT on api (first in order)
    A-->>I: access error (uid 2 is not technical)
    I->>A: observe ACCESS_DENIED (ir.module.module, search_read)
    I-->>U: access_denied on route api: not retried on shell
    U->>I: list modules --route shell
    I-->>U: ATTEMPT on shell (its own permission, UNKNOWN)
```

| Step | Result |
|---|---|
| Workspace not trusted | `shell` is `NOT_TRUSTED`; `api` still works |
| Both routes identified | `api`: uid 2, capabilities `server.version`, `api.json2`, `records.write`. `shell`: uid 1, capabilities `server.version`, `odoo.shell`, `records.write`. |
| API denial | `DENIED` on `api` only; the `shell` permission stays `UNKNOWN` |
| `LIST_MODELS --route shell` | `UNSUPPORTED`: the operation is JSON-2 only |
| The API key is revoked | `api` starts generation 1; `shell` is unchanged |
| `shell` reports 18.0, or database `acme_test` | `IDENTITY_MISMATCH` for every operation except `instance info` |

### 10.3 W3: Commander, two remote instances

The workspace `acme-upgrade` defines `staging`, an Odoo 20 instance with an
`api` route (provider `session`) and an `ssh` route. The user's global
settings define `production`, an Odoo 19 instance with an `api` route
(`os_store`, account `readonly-bot`), and trust the workspace.

| Check | Result |
|---|---|
| Where each instance comes from | `staging`: workspace; `production`: global, not committed with the workspace |
| Credentials | two plans: `session` for staging; `os_store` slot `turbodoo/json2/https://erp.example.com/acme/readonly-bot` for production |
| A denial on production | refuses on production only; staging still gets `ATTEMPT` |
| A revoked key on staging | only staging's `api` route is invalidated |
| staging through `ssh` | `CAPABILITY_UNKNOWN` until probed: the API's success says nothing about ssh |

### 10.4 Scenarios kept from the first contract

| Situation | Test |
|---|---|
| Odoo 20, limited user, several databases: a denial on `ir.model` says nothing about `res.partner` | `test_a_limited_user_denial_says_nothing_about_other_models` |
| Online on a Standard plan (D7): `api.json2` stays `UNKNOWN`, `instance info` still works | `test_a_plan_without_the_api_stays_unknown_and_refuses` |
| Odoo 18: JSON-2 `UNSUPPORTED` (D1), support `planned` | `test_odoo_18_has_no_json2_by_documentation` |
| Odoo 17 through a shell, Odoo 21 through JSON-2: not refused, marked untested | `test_an_untested_version_runs_what_its_route_was_shown_to_do` |
| A key expires (D12) | W2 and W3 tests |
| Groups changed: refresh | `test_refresh_starts_every_route_again` |

## 11. Feature areas and boundaries

The feature areas consume the same workspace resources through application
services, and **never import each other**:

| Feature | Uses | Owns | Issue |
|---|---|---|---|
| Development | source roots; optionally an instance's routes | addon scanning, source diagnostics | #5 |
| Instances | instances, routes, `InstanceSession` | `instance info`, read-only metadata | #6, #12 |
| Commander | two `InstanceSession`s | side-by-side comparison; transfers later, with their own design | later |
| Migration | source roots, instances | analysis first; any change needs a plan, a confirmation and a recovery path | later |
| Automation | the same services, non-interactively | scripts and CLI runs: credentials from `env` or `--credential-env` only | later |

Shared layers:
- `core`: these pure types.
- Workspace and settings services: reading and writing the settings files
  (#10).
- Connection services:
  - credential providers and the Manage Connections UI (#11);
  - route adapters, one child issue each (#12): JSON-2 first, through #6.

Each feature declares its own `OperationSpec`s. The name prefix
(`development.`, `instances.`) names the owner. When the feature packages
exist, `tests/test_layers.py` will forbid imports between them.

## 12. `turbodoo instance info INSTANCE` (implemented in #6)

The command is `turbodoo instance info INSTANCE [--route ROUTE]
[--workspace PATH] [--json]`, and it does the following:
1. It opens the settings, as in section 3.
2. It finds the instance by name. The CLI word is "instance"; internally
   this is an `InstanceDef`, and a route is chosen with `--route`.
3. It probes every route, or only the route given, each with its own
   credential plan (5.1).
4. It prints one report per route, the support level and whether the
   routes agree.

With `--json`:

```json
{
  "instance": {"name": "dev", "database": "acme_dev", "defined_in": "workspace"},
  "consistent": true,
  "routes": [
    {"scope": {"resource": "route", "name": "api", "locator": "http://localhost:8069",
               "instance": "dev", "kind": "json2", "database": "acme_dev"},
     "generation": 0,
     "server": {"version": "19.0", "series": "19.0", "database": null, "user_id": 2},
     "support": "initial_target", "verified": false,
     "capabilities": {"api.json2": {"state": "supported", "evidence": [{"kind": "probed", "...": "..."}]}},
     "permissions": []}
  ]
}
```

- The exit code is `0` when at least one route identified the instance,
  because the report is the result.
- It is `1`, with `Problem`s, when nothing could be learned.
- PR #9 added only the contract; #6 implements the command, with
  `--workspace DIR`, `--credential-env VAR` and `--timeout S`, and its
  siblings `turbodoo instance models|modules INSTANCE` and
  `turbodoo instance fields INSTANCE MODEL` (`--offset`, `--limit`, at most
  500 rows a page). In the TUI, **Instances > Inspect instance** shows the
  same report and the models, and Enter on a model its fields.

### 12.1 The JSON-2 adapter (#6): what it relies on, and what was checked

`turbodoo.services.json2.Json2Adapter`, standard library only (`urllib`):

| Step | Request | Read in the 19.0 and 20.0 sources | Live on 19.0 |
|---|---|---|---|
| version | `GET /web/version`, no key | `addons/rpc/controllers/__init__.py`: `auth='none'`, `{"version_info", "version"}` (U3 for a direct server) | yes |
| identity | `POST /json/2/res.users/context_get` | `addons/rpc/controllers/json2.py`, `auth='bearer'`; the context holds `uid` (D9) | yes, `uid` 2 |
| database | `X-Odoo-Database` | `odoo/http` `_get_session_and_dbname`: without a session cookie, the header's database is opened if `dbfilter` allows it, else none, and then `/json/2` is a 404. An authenticated answer therefore comes from that database: the identity reports it (U8) | yes |
| models | `ir.model` `search_count`, `search_read` (`model`, `name`, `state`, `transient`), ordered by `model` | the fields exist in both | yes, 147 models |
| modules | `ir.module.module` `search_count`, `search_read` (`name`, `shortdesc`, `state`, `latest_version`, `author`, `application`) | the fields exist in both | yes, 1448 modules |
| fields | `<model>/fields_get` with `attributes`; sorted and paged by Turbodoo | in both | yes |
| errors | 401 `werkzeug.exceptions.Unauthorized` "Invalid apikey"; 403 `odoo.exceptions.AccessError`; 404 `werkzeug.exceptions.NotFound` "the model ... does not exist"; 422 | `Json2Dispatcher.handle_error`, `serialize_exception` (U1 for these names) | 401 and 404, yes |

Odoo 20 differs in one point that matters here: the bearer key is checked
with the scope `rpc` (`bearer_scope='rpc'`), where 19 asks for a key without
scope. A key made for any RPC use works on both. **Odoo 20 was read in its
source, not run.** `core.sessions.VERIFIED` stays empty: one manual run is
recorded here, and an automated installation test does not exist yet.

The adapter never follows a redirect, never sends a plain-HTTP key through a
proxy, reads at most 8 MiB of an answer and never reads Odoo's `debug`
traceback. A 404 to the probe (or a page that is not Odoo's JSON) is
`api_unavailable`; a 404 for a model is `unsupported`; 502, 503, 504, a
timeout and a refused connection are `network`; anything unrecognised is
`unexpected_response`, never a permission.

**Integration test procedure (non-production only).** On a disposable
database of a local Odoo 19 or 20:

1. start the server, for example `odoo-bin -c odoo.conf -d DB` on a free
   port;
2. create a key for a test user with `odoo-bin shell -d DB`:
   `env['res.users.apikeys'].with_user(user).sudo()._generate(None, 'turbodoo-check', expiry)`
   and `env.cr.commit()`, and keep it in an environment variable, never in a
   file of the repository;
3. write a scratch workspace whose instance has a `json2` route to
   `http://127.0.0.1:PORT`, the database, and `credential: {"provider":
   "env", "variable": "VAR"}`;
4. run `turbodoo instance info|models|modules|fields ... --workspace DIR`,
   once with a wrong key (`authentication`, exit 1) and with an unknown model
   (`unsupported`);
5. stop the server, and delete the key (Preferences > Account Security, or
   `unlink()` in the shell).

Done on 2026-11-30 against Odoo 19.0 (Community, `turbodoo_example`), with
the results in the table.

### 12.2 The shell adapters (#12)

`turbodoo.services.shells`: `odoo_shell`, `docker_exec` and `ssh` start
`odoo-bin shell -d <the instance's database> [-c CONFIG] --log-level=warn`:

| Route | Argument list |
|---|---|
| `odoo_shell` | `[python] odoo_bin shell ...`, relative paths from the workspace root |
| `docker_exec` | `docker exec -i CONTAINER odoo shell ...`, or `docker compose -f FILE exec -T SERVICE odoo shell ...` |
| `ssh` | `ssh -o BatchMode=yes -o ConnectTimeout=10 -T [-p PORT] [-l USER] -- HOST '<quoted command>'` |

- They run only when the gate allows them: a workspace that is not trusted
  gets `not_trusted`, and nothing starts.
- **No prompt can happen.** The program runs in a session of its own, with no
  terminal; ssh's `BatchMode` turns its prompts off; `docker exec` gets no
  `-t`. Odoo's shell reads a script from a standard input that is not a
  terminal, so the standard input carries Turbodoo's own fixed, read-only
  script and then ends. (It cannot be `/dev/null`: the shell would then run
  nothing. Nothing the user types ever reaches it.)
- The script prints one marked JSON line: `odoo.release`'s version,
  `env.cr.dbname` and `env.uid` (the superuser: U7, now observed), or one
  page of `ir.module.module`. Odoo's shell rolls the transaction back when it
  ends; the script never commits.
- No secret is in the arguments (shell routes use provider `system`), and the
  child's environment lacks every credential variable the settings or
  `--credential-env` name.
- A timeout (the route's, 30 s by default) kills the program and whatever it
  started; it never blocks the interface (`asyncio`).
- Failures: a program that does not start, a timeout, or ssh's exit 255 are
  `network`; ssh's "Permission denied" is `authentication`; docker's
  "permission denied" on its socket is `access_denied`; any other exit is
  `unexpected_response`, with the last line of stderr.
- Operations: `instance info` and `instance modules --route R`. Models and
  fields stay JSON-2 operations (9.1).

Tested with fake `odoo-bin`, `docker` and `ssh` executables on `PATH`. The
`odoo_shell` route was run on 2026-11-30 against Odoo 19.0
(`turbodoo_example`), next to its JSON-2 route: both reported 19.0 and the
same database, the shell as user 1, the API key as user 2, so `instance info`
said the routes agree. Docker and ssh were not run against real hosts.

## 13. Security expectations for every implementation

- No secret in source code, settings, logs, problems, reports, fixtures or
  recordings. Synthetic fixtures only, and integration tests are opt-in,
  against test instances only (#12).
- The target identity is explicit: every result and problem names the
  instance, the route and the database.
- **Changes to records** follow [oql.md](oql.md), section 6, and nothing
  else changes data:
  - only through a JSON-2 route whose settings say `"writes": true`, for the
    user's own instances or in a trusted workspace; every other route, and
    every source root, stays read-only;
  - each change is previewed (the target, the statement, the exact records),
    confirmed on its own, applied to the previewed ids only, and written to
    a journal outside the workspace first; Undo writes the reverse statement
    for the user to read;
  - a capability is never enough on its own to authorize a write: `CONFIRM`
    needs the user's confirmation every time.
- No route inherits privileges from another, and no refusal falls back to
  another route.
- Programs run only in trusted workspaces, with argument lists and no shell
  strings.
- A secret goes only to its route's origin, never across a redirect, and is
  stored only under its own slot.
- Plain HTTP beyond loopback is used only with `insecure_http`.

## 14. What this PR contains

Pure types, standard library only, under the layer rule of
`tests/test_layers.py`:

| Module | Contents |
|---|---|
| `core/problems.py` | `ErrorCode`, `Problem`, `Outcome` |
| `core/versions.py` | `OdooVersion`, `parse_version`, `SupportLevel`, `support_level` |
| `core/instances.py` | `RouteKind`, `CredentialProvider`, `CredentialRef`, `RouteDef`, `InstanceDef`, `parse_instance`, `normalise_url`, `CredentialPlan`, `credential_plan`, `secret_slot` |
| `core/workspace.py` | `SettingsScope`, `SourceRoot`, `Settings`, `parse_settings`, `Workspace`, `open_workspace`, `settings_path`, `SCHEMA` |
| `core/capabilities.py` | `State`, `Evidence`, `EvidenceKind`, `Capability`, `PRIMARY`, `Finding`, `PermissionKey`, `Scope`, `ServerIdentity`, `CapabilityReport`, `source_baseline`, `route_baseline` |
| `core/sessions.py` | `SourceSession`, `RouteSession`, `InstanceSession`, `OperationSpec`, `Resource`, `Decision`, `Gate`, `VERIFIED`, and example operations |

Examples: `docs/architecture/examples/{local-addons,docker-compose,commander}`.

Tests, all synthetic:
- `test_workspace.py`
- `test_instances.py`
- `test_sessions.py`
- `test_versions.py`

The PR has no adapter, no HTTP, no program execution, no settings file I/O,
no credential storage, no CLI command and no TUI change.

## 15. Changes from the first contract (PR #9 at `5a6939e`)

| First contract | Now | Incompatibility |
|---|---|---|
| `ConnectionProfile`: one URL, one protocol | `InstanceDef` with a list of `RouteDef`s | `core/profiles.py` was removed; `parse_profile` became `parse_instance` |
| `OdooTarget`: `LOCAL_SOURCE` or `ODOO_INSTANCE` | `SourceRoot` (a workspace resource) and `InstanceDef`; report scope `Scope` | `core/targets.py` was removed; `CapabilityReport.target` became `.scope`; the JSON key `target` became `scope` |
| Server-side access as a future third target kind | routes of the same instance (`odoo_shell`, `docker_exec`, `ssh`; `postgres` refused) | — |
| Workspace deferred; profiles in `config.json` | `.turbodoo/settings.json` and global `settings.json`, schema 1, with precedence and trust | the settings file and its shape changed |
| Credential order: environment, keyring, prompt | one provider per route, no fallback; `env` opt-in and named; `--credential-env` per command | `CredentialSource`, `credential_sources` and `default_env_name` were removed; there is no `TURBODOO_<NAME>_API_KEY` default |
| `allow_http` per profile | `insecure_http` per route, as risk acceptance | the setting was renamed |
| `TargetSession`, one report | `InstanceSession` holding a `RouteSession` per route, plus `SourceSession` | the types were renamed; invalidation is per route |
| `SupportLevel` refused 18, 17 and older, and newer versions | the level is information; capabilities decide; `OUT_OF_SCOPE` and `UNKNOWN` became `UNTESTED`; `VERIFIED` is empty | operations on 17 or 21 are no longer refused because of the version |
| `ErrorCode.INVALID_PROFILE`; `Problem.profile` | `invalid_settings`; `Problem.instance`, `route`, `source`, `setting`; new codes `no_route`, `not_trusted`, `identity_mismatch` | the JSON code `invalid_profile` changed |
| Operation names `instance.info`, `addons.scan` | `instances.info`, `development.addons.scan` (owner prefix) | renamed |
| `turbodoo instance info PROFILE` | `turbodoo instance info INSTANCE [--route R]` | the argument is an instance name |

Nothing outside `core`, the tests and this document used the removed types,
so no released interface changed. Release 0.1.0 has no such command.

## 16. Review answers applied, and open questions

Answers from review 6100011236, now in the contract:
- **Q1**: no global API key; `env` only when named (5.1).
- **Q2**: exit `1`, with stable codes in the JSON (9.3).
- **Q3**: session-only reports, explicit refresh, invalidation per route,
  no fixed expiry (8.1).
- **Q4**: trust is set explicitly per route; private addresses are not
  trusted by themselves (4.3).
- **Q5**: synthetic fixtures only, with no claim of verified behaviour;
  `VERIFIED` is empty (6).

Open questions for the next review:
1. **R1: a private workspace file?** Should a workspace also have a
   git-ignored `.turbodoo/settings.local.json` for instances that stay with
   the folder but not with the team? The proposal is to keep two scopes for
   now: workspace for shared instances, global for private ones (3.1).
2. **R2: route choice.** The first route in the user's order runs an
   operation, unless the user names another (8.5). Is that enough, or should
   an instance name a default route per feature, for example "Commander
   uses `api`"?
3. **R3: the granularity of trust.** Trust is per workspace (3.5). Should a
   trusted workspace still confirm each program-running route the first
   time it is used? Should a `session` prompt in an untrusted workspace show
   the endpoint more prominently, so that a cloned file cannot pass as a
   familiar server?
4. **R4: superuser shells.** A shell route probably bypasses access rights
   (U7). Should read-only shell operations need a per-session confirmation
   that says so, before the first one runs?
5. **R5: comparing identities.** If a JSON-2 route cannot learn its database
   (U8), the comparison in 8.4 is partial for API-only instances. Is
   comparing the configured database with what shell routes report enough?
