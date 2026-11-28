# Targets, connection profiles and capabilities

Status: **proposal for review** (Issue
[#4](https://github.com/divengine/turbodoo/issues/4)). This document defines
the contract that #5 (local addons) and #6 (read-only remote metadata) build
on. The PR that adds it also adds the contract's pure types in
`turbodoo.core` and their synthetic tests (section 12). It connects to
nothing: there is no network code, no Odoo access and no credential handling.

It refines [reuse-study.md](reuse-study.md), sections 5, 7.3, 7.5 and 9. When
a detail differs, this document says so.

## 1. Summary

```mermaid
flowchart LR
    P["ConnectionProfile<br/>(settings: URL, database,<br/>protocol, credential ref)"] -->|reaches| T
    F["a folder path"] --> T["OdooTarget<br/>LOCAL_SOURCE | ODOO_INSTANCE"]
    T --> S["TargetSession<br/>(memory only)"]
    S --> R["CapabilityReport<br/>generation, identity,<br/>capabilities, permissions"]
    O["OperationSpec<br/>(what an operation needs)"] --> G{"session.require()"}
    R --> G
    G -->|ALLOW| Run["run it"]
    G -->|ATTEMPT| Probe["run it read-only;<br/>record the result"]
    G -->|REFUSE| Pr["Problem<br/>(code, message, evidence)"]
```

- An **`OdooTarget`** is *what* Turbodoo inspects. It is either a local folder
  of addons or a running instance.
- A **`ConnectionProfile`** is *how* an instance is reached. It holds a URL,
  an optional database, a protocol and a reference to where the key comes
  from, never the key itself.
- A **`TargetSession`** holds what is known about one target during one run,
  in a **`CapabilityReport`**. The report is never saved.
- Each fact in the report is one of `SUPPORTED`, `UNSUPPORTED`, `UNKNOWN` or
  `DENIED`, with **evidence**. A fact is either a **capability** (what the
  target offers) or a **permission** (what this user may do on one model).
- **`require()`** fails closed. Nothing unknown is ever reported as allowed.
- Failures are **`Problem`s** with stable codes. The CLI, the TUI and, later,
  MCP show them the same way.

## 2. The Odoo facts this rests on

### 2.1 Documented

These statements were checked verbatim against the official 19.0 and 20.0
pages on 2026-11-28. **Level: documented** ([reuse-study.md, 0](reuse-study.md#0-how-to-read-this-document)).
D1 to D6 are the study's statements, and D7 onwards are new.

| # | Statement | Pages |
|---|---|---|
| D1 | The JSON-2 API: `POST /json/2/<model>/<method>`, `Authorization: bearer <API key>`, `Content-Type: application/json`, every argument named. | [JSON-2 19.0](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html), [20.0](https://www.odoo.com/documentation/20.0/developer/reference/external_api.html) |
| D2 | `X-Odoo-Database` is optional. It is "required when a single Odoo server hosts multiple databases and the dbfilter wasn't configured to use the Host header". | same |
| D3, D4, D5 | The `db` service was removed in Odoo 20 and Online 19.1. `common` and `object` (`/xmlrpc`, `/xmlrpc/2`, `/jsonrpc`) are deprecated and scheduled for removal in Odoo 22 and Online 21.1. `@route(type='jsonrpc')` controllers are not concerned. | [RPC 20.0](https://www.odoo.com/documentation/20.0/developer/reference/external_rpc_api.html) |
| D6 | "All operations are validated against the access rights, record rules and field accesses of the user." | JSON-2 19.0, 20.0 |
| D7 | "Access to data via the external API is only available on Custom Odoo pricing plans. Access to the external API is not available on One App Free or Standard plans." | JSON-2 19.0, 20.0; RPC 20.0 |
| D8 | `GET /web/version` replaces `version()`. Its example answer is `{"version_info": [19, 0, 0, "final", 0, ""], "version": "19.0"}`. | JSON-2 19.0, 20.0 (the 20.0 page shows the same 19.0 example) |
| D9 | The user's own ID is read with `res.users/context_get` and no ID. "The current user is extracted from the API key." | JSON-2 19.0, 20.0 |
| D10 | An error answer is JSON with `name` (the exception's full name), `message`, `arguments`, `context` and `debug` (a traceback). The 401 example is `werkzeug.exceptions.Unauthorized`, with message "Invalid apikey". | JSON-2 19.0, 20.0 |
| D11 | "All calls to the JSON-2 endpoint run in their own SQL transaction". "It is not possible to chain multiple calls inside a single transaction." | JSON-2 19.0, 20.0 |
| D12 | API keys last at most three months, and a key is shown only once, when it is created. | JSON-2 19.0, 20.0 |

**Correction to reuse-study.md, 5.2.** The study called the limit by hosting
plan "reported, not in the official developer documentation". It is in the
documentation (D7). The study's paragraph is updated by this PR.

### 2.2 Not documented: verify on installations first (#6)

| # | Question | Why the contract does not depend on the answer |
|---|---|---|
| U1 | Which HTTP status and `name` an access-rights or record-rule denial returns (perhaps `odoo.exceptions.AccessError`) | Failures are classified by the adapter (#6) from status **and** `name`. Anything not recognised is `UNEXPECTED_RESPONSE`, never a permission. |
| U2 | What a database without the external API (D7) answers | It is classified as `API_UNAVAILABLE`, and `api.json2` stays `UNKNOWN` (section 7.2). |
| U3 | Whether `/web/version` answers without a key, behind every proxy, on every hosting type | `instance info` reports what it gets. It does not require an answer. |
| U4 | The version strings of Online intermediate releases (assumed to look like `saas~19.1`) | `version_info` is preferred, and an intermediate release is kept as its own series (section 5). |
| U5 | Whether a non-administrator may read `ir.model`, `ir.module.module` or `fields_get` | Permissions are per model and method, and are learned by trying (section 6). |
| U6 | How servers redirect (http to https, a path prefix) | A key is never sent across origins (section 4.3). |

## 3. `OdooTarget`

| Kind | Example | Reached through | First used by |
|---|---|---|---|
| `LOCAL_SOURCE` | `./addons`, a clone of an addons repository | the path, no profile | #5 `turbodoo addons scan PATH` |
| `ODOO_INSTANCE` | an Odoo 20 staging server, an Odoo.sh build | a `ConnectionProfile` | #6 `turbodoo instance info PROFILE` |

A target records an identity, and never a credential:
- a local folder: its path;
- an instance: the profile name, the normalised URL and the database, if
  the profile names one.

What the server says about itself (its version and the user ID) is learned
in the session, as `ServerIdentity`. It is not stored in the target, so a
target is the same object before and after a connection.

**Future server-side access** (ssh, `odoo-bin`, PostgreSQL) will be a **third
kind**, with capabilities of its own (for example `server.shell` and
`server.database`). It will be designed when its first use case is accepted.
It is never inferred from an instance: being able to reach a server's API
says nothing about access to its shell or its database. Its profiles will
name the host and the account explicitly, and anything that changes data
will need a visible plan and a confirmation (section 11).

**Terminology.** "Target" is the internal word for anything Turbodoo
inspects. In the CLI and the TUI, a running Odoo is an **instance**
(`turbodoo instance info PROFILE`), and a folder of addons is **addons**
(`turbodoo addons scan PATH`). The CLI never asks the user for a "target".

**Workspace** (named in #4) is deferred. The settings' set of profiles plays
that role for now. A `Workspace` type will come with its first use case,
which is likely comparing a local folder with an instance.

## 4. `ConnectionProfile`

### 4.1 In the settings

Profiles are stored in `$XDG_CONFIG_HOME/turbodoo/config.json` under
`profiles`. Reading and writing the file is #6's work. The contract here is
the validation of one entry (`core.profiles.parse_profile`).

```json
{
  "profiles": {
    "staging": {
      "url": "https://staging.example.com",
      "database": "staging_20",
      "protocol": "auto",
      "credential": {"env": "TURBODOO_STAGING_API_KEY", "keyring": false}
    },
    "local": {"url": "http://localhost:8069"}
  }
}
```

| Setting | Rule |
|---|---|
| name | 1-64 characters: `a-z`, `0-9`, `-`, `_` |
| `url` | `https://` only, except `http://` for loopback hosts, or for other hosts with `"allow_http": true` (for example a docker-compose host `http://odoo:8069`). No user name or password, no query, no fragment. It is normalised: lowercase, without the default port or a trailing `/`. A path prefix is kept. |
| `database` | optional. Sent as `X-Odoo-Database` only when set (D2). |
| `protocol` | `auto` (the default), `json2` or `legacy_rpc`. See section 5. |
| `credential.env` | the environment variable that may hold the key. By default it is per profile: `TURBODOO_<NAME>_API_KEY`. |
| `credential.keyring` | `true` only to select the OS keyring explicitly, through the optional extra `turbodoo[keyring]` (#6). |
| anything else | refused, with every problem reported at once. A typo such as `databse` is an error, not ignored. |
| `api_key`, `password`, `token`, `secret`, `key`... | **refused**, with "secrets never go in a profile", at the top level and in `credential`. The value is never echoed in the problem. |

### 4.2 Where the key comes from

The order follows the review decision in reuse-study.md, 11.2 #5
(`core.profiles.credential_sources`):

1. the profile's environment variable;
2. the OS keyring, if the profile selects it and a secure backend exists;
3. a prompt that does not echo the key, **only in an interactive run**.

In a non-interactive run (CI, `--json`, stdin that is not a terminal), a
missing key is `CREDENTIAL_UNAVAILABLE`, naming the profile and the sources
tried.

**Refinement of reuse-study.md, 7.5.** The study named a global
`TURBODOO_API_KEY`. This contract uses **one variable per profile** by
default, because a global variable would send the same key to whichever
profile is used, which means to another server. Whether a global variable is
accepted at all is question Q1 (section 13).

### 4.3 The key and the server

- A key is sent only to the profile's **origin** (`ConnectionProfile.origin`:
  scheme, host and port), and never across a redirect to another origin (U6).
- A key never appears in a profile, a `Problem`, a report, a log or a test
  recording.

## 5. Versions and protocols

`core.versions` implements the policy of reuse-study.md, 5.1:

| Server major | `SupportLevel` | Operations beyond `instance info` |
|---|---|---|
| 19, 20 | `INITIAL_TARGET` | allowed, subject to capabilities and permissions |
| 18 | `PLANNED` | refused: "planned (through the legacy RPC) but not supported yet" |
| 17 and older | `OUT_OF_SCOPE` | refused |
| 21 and newer | `UNKNOWN` | refused: "newer than this Turbodoo knows; it is not assumed to work" |

- The version comes from `/web/version`: `version_info` first, then the
  `version` string (D8). The reported string is kept as written.
- An Online intermediate release (`x.1`, `x.2`...) keeps its own series and
  is flagged `is_saas`. It shares the support level of its major version,
  but **compatibility is claimed per exact series**, in reuse-study.md, 5.3.
  For example, Online 19.1 already lost the `db` service (D3) and 19.0 did
  not.
- The support level is Turbodoo's policy, **not a claim of compatibility**.

Protocol selection (the adapters are #6, and the legacy one comes later):

| `protocol` | 19, 20 | 18 |
|---|---|---|
| `auto` | JSON-2 only, never a silent fallback to the legacy RPC | the legacy RPC, once its adapter exists; until then `UNSUPPORTED` |
| `json2` | JSON-2 | `UNSUPPORTED` (D1: from 19) |
| `legacy_rpc` | refused while no legacy adapter exists | as `auto` |

## 6. Capabilities and permissions

### 6.1 States and evidence

| State | Meaning | Example |
|---|---|---|
| `SUPPORTED` | offered, and the evidence says how we know | `api.json2` after an authenticated call succeeded |
| `UNSUPPORTED` | this target cannot do it: its kind, version, protocol or Turbodoo's policy | `api.json2` on Odoo 18 (documented); `records.write` (policy) |
| `UNKNOWN` | not established, or the probe was inconclusive | `api.json2` on Odoo 20 before any call (documented, not yet seen) |
| `DENIED` | offered, but this identity may not use it | `search_read` on `ir.model` for a user without access |

Each finding carries `Evidence`:
- `kind`: `documented`, `probed`, `configured`, `policy` or `error`;
- `detail`, for people;
- `ref`: a fact number such as `D1`, a request with its status, or an
  exception name;
- `observed_at`: given by the caller, because the core never reads the clock.

Evidence never holds a key or a traceback. The `debug` field of D10 is not
stored.

### 6.2 Capabilities: what the target offers

These capabilities have a use case. Each new one will come with its own.

| Capability | Local folder | Instance, before probing | Instance, after `instance info` |
|---|---|---|---|
| `source.read` | `UNKNOWN` until read (#5) | `UNSUPPORTED` (configured) | `UNSUPPORTED` |
| `server.version` | `UNSUPPORTED` | `UNKNOWN` | `SUPPORTED` (probed) if `/web/version` answered |
| `api.json2` | `UNSUPPORTED` | `UNKNOWN` | `SUPPORTED` if `context_get` succeeded; `UNSUPPORTED` on 18 or older (D1); `UNKNOWN` with error evidence if refused or unavailable |
| `api.legacy_rpc` | `UNSUPPORTED` | `UNKNOWN` | `UNKNOWN` (no adapter yet) |
| `records.write` | `UNSUPPORTED` (policy) | `UNSUPPORTED` (policy) | `UNSUPPORTED` (policy) |

### 6.3 Permissions: what this user may do

A permission is a finding keyed by **(model, Odoo method)**, for example
`(ir.model, search_read)` or `(res.partner, fields_get)`.
- It is learned by trying the operation, because Odoo has no documented
  general way to ask in advance (U5).
- `SUPPORTED` on `api.json2` says nothing about any model.
- `DENIED` on one model says nothing about another.

**Record rules filter silently** (D6). A successful `search_read` returns
what *this user* can see, not every record. A permission therefore means "the
call is allowed", never "the result is complete". Results in #6 must say
"as seen by user N", using the user ID from D9.

## 7. Session lifecycle

### 7.1 Generations

```mermaid
stateDiagram-v2
    [*] --> Baseline: session created (profile chosen)
    Baseline --> Identified: /web/version answered (identify)
    Identified --> Probed: context_get succeeded (api.json2 SUPPORTED)
    Probed --> Probed: reads record permissions (SUPPORTED / DENIED)
    Identified --> Baseline: invalidate (new generation)
    Probed --> Baseline: invalidate (new generation)
    Baseline --> [*]: the program ends (nothing is written)
```

A `CapabilityReport` belongs to **one session and one generation**. It is
never stored with a profile (reuse-study.md, 11.2 #6). To **invalidate** is to
start a new generation from the baseline. The identity and the permissions
are forgotten, and the next operation must identify the server again.

| Trigger | Effect |
|---|---|
| A connection, or `instance info` | probe: `identify`, then `api.json2` |
| `AUTHENTICATION` from any call (key revoked or expired: D12) | invalidate; `api.json2` becomes `UNKNOWN` with the error as evidence |
| The server reports another identity (version or user ID) | invalidate, then record the new identity |
| The user asks to refresh (for example after their groups changed) | invalidate |
| Another profile is chosen | another session; the old one is dropped |
| `ACCESS_DENIED` on (model, method) | that permission becomes `DENIED`; nothing else changes |
| `NETWORK`, `UNEXPECTED_RESPONSE` | nothing changes: they say nothing about rights |

Idle time is not a trigger in this version. Whether long sessions such as the
TUI should expire findings after a while is question Q3.

### 7.2 What a failure may change

The rule is that a failure changes only what it shows
(`TargetSession.observe`):

- An access error on `(ir.model, search_read)` marks that pair `DENIED`. It
  does not mark `api.json2`, and it does not mark another model.
- `API_UNAVAILABLE` on `api.json2` leaves it `UNKNOWN` with error evidence,
  not `UNSUPPORTED`, because "absent", "blocked by the plan" (D7) and
  "blocked by a proxy" cannot be told apart yet (U2).
- `UNSUPPORTED` with a capability marks it `UNSUPPORTED`.

## 8. Operations, the gate and problems

### 8.1 `OperationSpec` and `require()`

Each service declares what its operation needs, as data next to its code:

```python
INSTANCE_INFO = OperationSpec("instance.info", any_version=True)
LIST_MODELS   = OperationSpec("instance.models", requires=(Capability.API_JSON2,),
                              permission=PermissionKey("ir.model", "search_read"))
SCAN_ADDONS   = OperationSpec("addons.scan", kinds=frozenset({TargetKind.LOCAL_SOURCE}),
                              requires=(Capability.SOURCE_READ,))
```

`session.require(spec)` checks the following, in order:

1. `mutating`: always `REFUSE` with `READ_ONLY` in this version.
2. The target kind: `REFUSE` with `UNSUPPORTED`, for example `instance info`
   on a folder.
3. For an instance, unless `any_version` is set:
   - no identity: `REFUSE` with `CAPABILITY_UNKNOWN` ("connect first");
   - a support level other than `INITIAL_TARGET`: `REFUSE` with
     `UNSUPPORTED`.
4. Each required capability must be `SUPPORTED`. Otherwise `REFUSE`:
   - `UNKNOWN` gives `CAPABILITY_UNKNOWN`;
   - `UNSUPPORTED` gives `UNSUPPORTED`;
   - `DENIED` gives `ACCESS_DENIED`.

   The refusal carries the finding's evidence.
5. The permission:
   - `SUPPORTED` gives `ALLOW`;
   - `DENIED` gives `REFUSE` with `ACCESS_DENIED`;
   - `UNKNOWN` gives **`ATTEMPT`**: the operation is read-only, so the call
     itself is the probe, and the service must record its result as
     `SUPPORTED` or `DENIED`.

`ATTEMPT` is the only path on which something not yet established leads to a
call. It is limited to read-only operations, and its result is never shown
before the call has succeeded. Capabilities never get `ATTEMPT`: they are
probed once, by the connection, and an operation is refused until then.

### 8.2 `Problem` and `Outcome`

`Outcome[T]` is a value or problems, never both. A `Problem` has these fields:
- `code` and `message`;
- where it happened: `profile`, `capability`, `model`, `method` (the Odoo
  method) and `operation` (Turbodoo's operation);
- `evidence`.

| `ErrorCode` | Meaning |
|---|---|
| `invalid_profile` | the profile is wrong; nothing was sent |
| `credential_unavailable` | no source gave a key, and no prompt was allowed |
| `authentication` | the target refused the key (D10: 401) |
| `access_denied` | the key is valid, but this user may not do this |
| `api_unavailable` | no usable API: absent, or blocked by the plan (D7) or a proxy |
| `unsupported` | this target, version or protocol cannot do it |
| `capability_unknown` | not established yet: refused, never assumed |
| `read_only` | a mutating operation; none is allowed yet |
| `network` | no answer, a TLS failure or a timeout |
| `unexpected_response` | an answer Turbodoo cannot interpret |

The values are stable and appear in `--json` output. The CLI keeps exit code
`1` for every failure (reuse-study.md, 9.1), and the code is in the JSON and
on stderr. Whether some codes should get exit codes of their own is question
Q2.

## 9. Scenarios

These scenarios are all tests in `tests/test_sessions.py`, on synthetic data.

| # | Situation | What the contract does |
|---|---|---|
| S1 | A developer has an addons clone and no server (#5). | `LOCAL_SOURCE` target. Server capabilities are `UNSUPPORTED`. The scan is refused until the folder has been read; `instance info` is refused as not applicable. |
| S2 | An integrator has an Odoo 20 staging server, a key of a user without technical rights, and several databases on one host. | The profile sets `database`. The walkthrough follows. |
| S3 | An Odoo Online database on a Standard plan (D7). | `/web/version` answers and `context_get` fails. `api.json2` stays `UNKNOWN` with error evidence. `instance info` still says what the instance is; metadata operations are refused. |
| S4 | A customer is still on Odoo 18. | It is identified, and `api.json2` is `UNSUPPORTED` (D1). Operations are refused as "planned". The walkthrough follows. |
| S5 | Odoo 17, or a future Odoo 21. | Out of scope, or not assumed: refused with a reason. |
| S6 | An administrator with ssh and PostgreSQL wants server work. | A future third target kind, never inferred from an API profile (section 3). |
| S7 | The key expires mid-session (three months at most: D12). | `AUTHENTICATION`: a new generation; everything must be probed again. |
| S8 | The user's groups were changed while the TUI was open. | The user refreshes: a new generation, and the earlier `DENIED` is forgotten. |

### 9.1 Walkthrough S2: Odoo 20 staging, limited user

```mermaid
sequenceDiagram
    actor U as Integrator
    participant C as turbodoo instance info staging
    participant S as TargetSession
    participant O as Odoo 20 (staging_20)
    U->>C: TURBODOO_STAGING_API_KEY=... turbodoo instance info staging
    C->>S: require(INSTANCE_INFO)
    S-->>C: ALLOW (any version)
    C->>O: GET /web/version
    O-->>C: version_info [20,0,...]
    C->>S: identify(20.0): api.json2 UNKNOWN (documented D1)
    C->>O: POST /json/2/res.users/context_get (bearer key, X-Odoo-Database: staging_20)
    O-->>C: 200, the user's context
    C->>S: api.json2 SUPPORTED (probed)
    U->>C: turbodoo instance models staging   (#6)
    C->>S: require(LIST_MODELS)
    S-->>C: ATTEMPT (ir.model search_read not established)
    C->>O: POST /json/2/ir.model/search_read
    O-->>C: access error (U1)
    C->>S: observe(ACCESS_DENIED, ir.model, search_read)
    C-->>U: access_denied: search_read on ir.model is denied for this user
```

The report after these steps:

| Finding | State | Evidence |
|---|---|---|
| `server.version` | `SUPPORTED` | probed: `GET /web/version 200` |
| `api.json2` | `SUPPORTED` | probed: `POST /json/2/res.users/context_get 200` |
| `source.read` | `UNSUPPORTED` | configured: an instance gives no access to its files |
| `records.write` | `UNSUPPORTED` | policy: read-only |
| permission `(ir.model, search_read)` | `DENIED` | error: the exception name the server returned |
| permission `(ir.module.module, search_read)` | `UNKNOWN` | not established: the next listing of modules is an `ATTEMPT` |

### 9.2 Walkthrough S4: Odoo 18

1. `instance info` is `ALLOW` (`any_version`). `/web/version` answers
   `version_info [18, 0, ...]`.
2. `identify` records the identity. `api.json2` becomes `UNSUPPORTED` with
   documented evidence (D1: from 19). No JSON-2 call is made.
3. `instance info` reports the version, the support level `planned` and why.
   It exits with 0, because the information was obtained.
4. `instance models` is `REFUSE` with `UNSUPPORTED`: "Odoo 18.0 is planned
   (through the legacy RPC) but not supported yet". Nothing is sent.

| Finding | State | Evidence |
|---|---|---|
| `server.version` | `SUPPORTED` | probed |
| `api.json2` | `UNSUPPORTED` | documented: D1 |
| `api.legacy_rpc` | `UNKNOWN` | not established (no adapter) |
| `records.write` | `UNSUPPORTED` | policy |

## 10. `turbodoo instance info PROFILE` (implemented in #6)

`turbodoo instance info PROFILE` does the following:
1. it reads and validates the profile;
2. it gets the key, using the sources of section 4.2;
3. it identifies the server and probes `api.json2`;
4. it prints the report.

With `--json`, the output is `CapabilityReport.to_dict()` plus the support
level:

```json
{
  "target": {"kind": "odoo_instance", "locator": "https://staging.example.com",
             "database": "staging_20", "profile": "staging"},
  "generation": 0,
  "server": {"version": "20.0", "series": "20.0", "user_id": 7},
  "support": "initial_target",
  "capabilities": {
    "api.json2": {"state": "supported",
                  "evidence": [{"kind": "probed", "detail": "an authenticated call succeeded",
                                "ref": "POST /json/2/res.users/context_get 200",
                                "observed_at": "2026-11-28T12:00:00+00:00"}]}
  },
  "permissions": []
}
```

The output shows every capability; the example above lists only one. The
exit code is `0` when the instance was identified, even if some capabilities
are not `SUPPORTED`, because the report is the result. It is `1` with a
`Problem` when nothing could be learned (`invalid_profile`,
`credential_unavailable`, `network`...).

## 11. Security expectations for every implementation

- No secret in source code, settings, logs, problems, reports, test fixtures
  or recordings. Synthetic fixtures only, and no real endpoint (#6).
- The target identity is explicit: every result and problem names the
  profile, URL and database it is about.
- **Read-only by default**: `records.write` is `UNSUPPORTED` by policy, and
  `mutating` operations are refused.
  - Write operations need an accepted design first.
  - Each write will then need a visible plan of what changes, and an
    explicit confirmation.
  - A capability will never be enough on its own to authorize a write.
- A key is sent only to its profile's origin and never across a redirect to
  another origin.
- Failures fail closed: an unknown state refuses, and only a read-only
  `ATTEMPT` may act as a probe.

## 12. What this PR contains

Pure types, standard library only, under the layer rule of
`tests/test_layers.py`:

| Module | Contents |
|---|---|
| `core/problems.py` | `ErrorCode`, `Problem`, `Outcome` |
| `core/versions.py` | `OdooVersion`, `parse_version`, `SupportLevel`, `support_level` |
| `core/profiles.py` | `ConnectionProfile`, `Protocol`, `CredentialRef`, `CredentialSource`, `parse_profile`, `credential_sources`, `default_env_name` |
| `core/targets.py` | `TargetKind`, `OdooTarget` |
| `core/capabilities.py` | `State`, `Evidence`, `EvidenceKind`, `Capability`, `Finding`, `PermissionKey`, `ServerIdentity`, `CapabilityReport`, `baseline` |
| `core/sessions.py` | `TargetSession`, `OperationSpec`, `Decision`, `Gate`, and the operations of #5 and #6 as data |

Tests: `test_profiles.py`, `test_versions.py` and `test_sessions.py`, with
synthetic data only. The PR has no adapter, no HTTP, no settings file I/O,
no keyring, no CLI command and no TUI change.

## 13. Open questions for the review

1. **Q1: a global `TURBODOO_API_KEY`?** The proposal is to accept none. Each
   profile has its own variable, so one key cannot be sent to the wrong
   server (4.2). If a global variable is wanted for one-profile CI jobs,
   should it apply only when exactly one profile is selected, and say so?
2. **Q2: exit codes per error code?** The proposal is to keep `1`, with the
   code in the JSON and on stderr. Separate codes for `authentication` or
   `access_denied` would help scripts, but they widen the stable interface.
3. **Q3: should long TUI sessions expire their findings?** For example, after
   N minutes without a call, permissions would return to `UNKNOWN`. The
   proposal is no expiry for now, with a visible refresh command in the TUI
   once #6 adds one.
4. **Q4: `allow_http` for non-loopback hosts.** Should it be accepted for any
   host, or only for private-network addresses and single-label hosts
   (docker-compose)?
5. **Q5: the error mapping (U1, U2).** #6 must record which status and
   exception `name` an access denial and a plan restriction return, on real
   19 and 20 installations, before it maps them to `access_denied` and
   `api_unavailable`. Is a fixture-only mapping acceptable until then?
