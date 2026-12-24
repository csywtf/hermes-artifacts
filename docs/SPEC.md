# Hermes Artifacts — Plugin Spec (draft v0.1)

A way to **publish** self-contained HTML artifacts the agent makes, give them a
small hosted runtime (document store, identity, share links), and
manage everything from a page in the Hermes Desktop app.

Status: **decided (v0.1)** — ready to build M1. All decisions are recorded in §16.

---

## 1. Summary

Hermes today can write HTML files and show them in the app:

- `::preview{file="…"}` — inline widget in a message (sandboxed, no storage).
- `desktop_preview(open, url="/abs/path.html")` — full page beside the chat.

Neither is published. There is no URL, no hosting, no data, no sharing.

This plugin adds:

1. **Publish** — an agent tool (and desktop button) that publishes a single
   self-contained HTML file to a stable URL.
2. **A hosted runtime** for published artifacts: a per-artifact document store
   (small NoSQL, SQLite-backed), viewer identity, quotas.
3. **Sharing** — expiring, revocable share links; an artifact is owner-only
   until a link exists. Every link holder gets a visitor identity.
4. **A Desktop page** — "Artifacts" page to view each artifact, create share
   links, browse/edit/reset its data;
5. One **standalone service** (`artifactd`) that serves published pages and
   their data API from a separate origin, and an **admin API** the plugin uses.

The artifact remains one self-contained HTML file authored by the agent. The
platform supplies the backend — "NiceGUI without the Python": no per-artifact
server code, one generic runtime.

### Non-goals (v1)

- No arbitrary server-side code (Python, JS workers) run for an artifact.
- No general query language or aggregation. Queries are a **bounded MongoDB-style
  filter object** (§5.4): structured JSON, never a query string; no `$where`,
  `$expr`, JavaScript, or regex in v1.
- No user accounts beyond the single Hermes owner per install. Every non-owner
  viewer comes through a share link and holds a visitor identity (personal
  link); "signed-in viewers" is deferred.
- No automatic publishing from hooks. Publishing is always an explicit action.
- No editing artifact HTML from the admin page (re-publish from the agent, or
  from the page's "publish new version" picker of a workspace file — see §9).
- No realtime (SSE/WebSocket) in v1. Deferred marker in §7.

---

## 2. Vocabulary

| Term | Meaning |
|---|---|
| **Artifact** | One published HTML file + its metadata + its data. Identified by an id; addressed by a URL slug. |
| **Version** | One immutable publish of the HTML bytes. Every publish creates a new version; all kept. |
| **Publish** | Copy an HTML file into the artifact's version store and (re)point the artifact at it. Explicit action only. |
| **Document** | One JSON value in one collection of one artifact's database. |
| **Collection** | A named group of documents inside one artifact (like a table/namespace). |
| **Viewer** | A person (or script) who reached a published URL through a share link. Roles: visitor or owner. |
| **Share link** | A random bearer URL that grants access to the artifact and its data until expiry or revocation; each opener gets a personal link bound to a visitor identity. |
| **Owner** | The single Hermes user (this install). Admin of every artifact. |
| **Runtime** | The JS API the published page gets (`window.artifacts`). |

---

## 3. System overview

```
                 ┌──────────────────────────── Hermes host (eris.csy.wtf) ────────────────────────────┐
                 │                                                                                     │
  Hermes agent ──┤  hermes-artifacts plugin (Python)                                                   │
  (tools)        │    tools: artifact_publish / update / list / share / revoke / delete                │
                 │    plugin_api.py:  /api/plugins/hermes-artifacts/*  (admin proxy, owner-authed)     │
                 │        │                                                                            │
                 │        ▼  HTTP + admin token (secret)                                               │
                 │  artifactd  ── SQLite (artifacts.db) + content store (html/versions)                │
                 │        │                                                                            │
                 │        ▼                                                                            │
  viewer  ───────┼── Caddy ──► eris-artifacts.csy.wtf  (separate origin, no Hermes cookies)                       │
  browser        │                 GET /a/<slug>/          published HTML (+ injected SDK bootstrap)   │
                 │                 GET /sdk/artifacts.js    JS client                                      │
                 │                 /a/<slug>/api/…          data API (cookie-authed viewer session)       │
                 │                                                                                     │
  Hermes Desktop ┤  desktop/plugin.js   route /artifacts + sidebar "Artifacts"                        │
                 │    calls ctx.rest → plugin_api.py → artifactd admin API                             │
                 └─────────────────────────────────────────────────────────────────────────────────────┘
```

### Why a sidecar service and not just `plugin_api.py`

- Hermes gateway plugins can add tools, hooks, commands, and the
  `plugin_api.py` namespace `/api/plugins/<id>` — but **not** arbitrary public
  web routes on their own origin.
- Published artifacts must be reachable by external viewers (share-link
  visitors) and **must not
  share an origin with the Hermes gateway/webapp** (cookies, admin API).
- So `artifactd` is a small standalone HTTP service (Python stdlib or FastAPI,
  SQLite) in the same repository, run as a container beside Hermes, fronted by
  Caddy at its own hostname. The plugin tools and `plugin_api.py` talk to it
  over HTTP with an admin token.
- This mirrors the `artifact-relay` pattern (plugin + service shipped
  separately, one repo).

### Components

| Component | Language | Runs as | Auth to artifactd |
|---|---|---|---|
| `artifactd` | Python | Docker container (compose profile), port 9131 | — |
| Hermes agent plugin | Python | Hermes gateway process | `Authorization: Bearer $ARTIFACTS_ADMIN_TOKEN` |
| `desktop/plugin.js` | ESM/JSX | Hermes Desktop renderer | none — via `ctx.rest` → `plugin_api.py` → admin token |
| Artifact runtime (`sdk/artifacts.js`) | JS | served by artifactd into published pages | viewer session cookie (`art_sess`), origin-scoped to `eris-artifacts.csy.wtf` |

---

## 4. Repository layout (unified package)

```
hermes-artifacts/
├── plugin.yaml                  # Hermes plugin manifest (agent side)
├── __init__.py                  # register(): tools, config, secret names
├── tools.py                     # artifact_* tool handlers → artifactd admin API
├── plugin_api.py                # admin proxy for desktop plugin: /api/plugins/hermes-artifacts/*
├── lib/
│   └── client.py                # tiny artifactd admin HTTP client (used by tools + plugin_api)
├── artifactd/
│   ├── app.py                   # HTTP server (stdlib http.server or FastAPI)
│   ├── store.py                 # SQLite schema, migrations, queries
│   ├── auth.py                  # owner/visitor session resolution, cookie signing
│   ├── serve.py                 # page rendering, SDK bootstrap, static
│   └── Dockerfile
├── static/
│   ├── artifacts.js             # viewer SDK (window.artifacts)
│   └── artifacts.css            # minimal admin fallback (v2)
├── desktop/
│   └── plugin.js                # Hermes Desktop page: /artifacts
├── skill/
│   └── SKILL.md                 # optional: teaches the agent the tools + URL format
├── tests/
└── README.md
```

Install (agent plugin): `hermes plugins install <owner>/hermes-artifacts`
Unified desktop side picked up from `$HERMES_HOME/plugins/hermes-artifacts/desktop/plugin.js`.
Service: `docker compose up -d artifactd` with env/secrets; Caddy route config in repo.

Config (Hermes):
- `plugins.entries.hermes-artifacts.settings.base_url` — e.g. `https://eris-artifacts.csy.wtf`
- secret env: `ARTIFACTS_ADMIN_TOKEN` (never in config.yaml, never shown to models or browsers)

---

## 5. Data model

### 5.1 Artifact

| Field | Type | Notes |
|---|---|---|
| `id` | text PK | opaque id, e.g. `art_` + 16 base32 chars |
| `slug` | text UNIQUE | URL component `[a-z0-9][a-z0-9-]{1,62}`; collision → error |
| `title` | text | 1–200 chars |
| `description` | text | optional, ≤ 500 |
| `owner` | text | Hermes profile/user id (single owner in v1) |
| `status` | text | `published` \| `unpublished` |
| `current_version` | int | latest published version |
| `created_at` / `updated_at` | int (unix ms) | |

Delete is hard (see §12); there is no `deleted_at`.

### 5.2 Version

| Field | Type | Notes |
|---|---|---|
| `artifact_id` | text | FK |
| `version` | int | 1, 2, … per artifact |
| `sha256` | text | content hash |
| `bytes` | int | size |
| `html` | blob | stored in `contents/<sha256>` on disk (or blob column); dedupe by sha |
| `entry_note` | text | optional "what changed" |
| `created_at` | int | |

Versions are immutable; the artifact points at `current_version`. **No version
URLs:** `/a/<slug>/` always serves the current version, and old versions are
never served — they exist only as a record (bytes/date/note), because an old
page could talk to data whose format has since changed.

### 5.3 Document store

Logical model: **one document database per artifact**, collections inside it,
documents as JSON values with a string id and a revision counter.

- `collection`, `doc_id`: `[A-Za-z0-9_-]{1,64}`; `doc_id` may also include `.`.
- Body is any JSON value ≤ 256 KB; a `null` body on `put` is treated as delete.
- Every document has `_id` (= `doc_id`), `_rev` (starting at 1, incrementing on
  each write), `_created_at`, `_updated_at`.
- Optimistic concurrency: a write may carry `rev`; mismatch → `409 conflict`
  with the current rev. A blind `put` overwrites and bumps `_rev`.
- Optional TTL (`_expires_at`, ms epoch): lazily enforced on every read/find and
  by an hourly sweep. (Stored as an ordinary field; MontyDB has no native TTL.)

Engine: documents live in an embedded, file-based, MongoDB-compatible store —
**MontyDB** — one MontyDB "database" per artifact. Artifact metadata (artifacts,
versions, share links, events; §5.1, §5.2, §5.5, §5.6) stays in our own
`artifacts.db` SQLite file, managed by artifactd. Rationale and alternatives:

| Option | Language / storage | Mongo filter syntax | Maintenance | Verdict |
|---|---|---|---|---|
| **MontyDB** | Python; memory / flatfile / SQLite / LMDB | Yes — PyMongo-style `find({...})`, tested vs MongoDB 3.6–4.2 | Active (Nov 2026), 618★, BSD-3 | **Chosen** |
| Mongita | Python; own disk files | Subset: only `$eq $ne $gt $gte $lt $lte $in $nin`; update `$set/$inc/$push` only | Author has declared it abandoned; last release 2023 | No |
| TinyDB | Python; one JSON file | Python `Query()` DSL, not JSON filters; no ACID, no concurrency | Active | No |
| TinyMongo | Python; TinyDB/JSON, SQLite, DuckDB, Parquet | PyMongo-style | Active, newer | Fallback candidate |
| EJDB2 | C; single file | Own JQL string language | Active | No — string parsing is what we want to avoid |
| LiteDB / NeDB | .NET / JavaScript | Mongo-like | Active / fork-maintained | Wrong language for artifactd |

Fallback and portability guarantee: artifactd exposes the filter dialect
(§5.4) through its own API/SDK, so the engine is replaceable. If MontyDB
disappoints, the same JSON filter can be compiled to SQLite `json_extract`
queries without changing the API, SDK, or artifact HTML.

Reset semantics: reset a collection = drop that collection in the artifact's
MontyDB database; reset the artifact's data = drop the MontyDB database, recreate
it empty.

### 5.4 Query filter dialect (bounded MongoDB-style)

`find(collection, filter, opts)` takes a **structured JSON object** in
MongoDB query shape. Both sides stay structured — artifactd never parses a
query string.

Allowed:

- Implicit equality: `{"status": "open", "priority": 2}`
- Per-field operators: `$eq`, `$ne`, `$gt`, `$gte`, `$lt`, `$lte`, `$in`,
  `$nin`, `$exists`
- Logical combinators: `$and`, `$or`, `$nor` at the top level (arrays of filters,
  nesting allowed); `$not` at field level (`{"price": {"$not": {"$gt": 5}}}`)
- Dot paths for nested fields: `"meta.author": "casey"` (≤ 4 segments)
- Array membership, Mongo-style: `{"tags": "home"}` matches a doc whose `tags`
  array contains `"home"`; `{"votes.userId": {"$in": ["u1", "u2"]}}` works on
  arrays of subdocuments
- Equality against `_id` to fetch by key

Options:

- `sort`: `[{"field": 1 | -1}, …]` (≤ 5 keys)
- `limit`: default 50, max 200
- `skip`: max 10,000 (cursor pagination preferred)
- default order when no sort: `_id` ascending (stable cursor)

Rejected with `invalid` (never reaches the engine):

- `$where`, `$expr`, `$function`, `$accumulator` — no JavaScript on the server
- `$regex` / `$options`, `$text`, `$jsonSchema`, `$geo*`, `$mod` — v1 keeps the
  operator surface small and ReDoS-free; add later behind a named allowlist
- `$lookup`, `$graphLookup`, aggregation pipelines — single-collection only
- Filter JSON > 4 KB, nesting depth > 6, `$in`/`$nin` arrays > 200 values,
  > 8 top-level keys, field path segments not matching `[A-Za-z_][A-Za-z0-9_]*`

Cost bound: a queried collection is capped at 10,000 documents (§7.3), so every
`find` is a bounded scan; no query planner, no server-side scripts.

### 5.5 Share link

| Field | Type | Notes |
|---|---|---|
| `id` | text PK | |
| `artifact_id` | text | |
| `token_hash` | text | sha256 of the URL token; token never stored plaintext |
| `label` | text | optional "for Mom" |
| `created_at` | int | |
| `expires_at` | int nullable | null = never (the default); optional expiry when set |
| `revoked_at` | int nullable | revoking a link revokes every visitor identity minted from it |
| `last_used_at` | int nullable | |
| `uses` | int | counter |

Visitor (minted identity): one row per person who redeemed a share link. Every
share link mints one; no account exists anywhere.

| Field | Type | Notes |
|---|---|---|
| `id` | text PK | `vis_` + 16 chars — appears in the admin UI, never in URLs alone |
| `artifact_id` | text | |
| `share_id` | text | link that minted it |
| `secret_hash` | text | sha256 of the 32-byte URL secret; plaintext shown only in the personal URL |
| `created_at` / `last_seen_at` | int | |
| `expires_at` | int nullable | min(link expiry, own expiry) |
| `revoked_at` | int nullable | |

Share URL: `https://eris-artifacts.csy.wtf/s/<share_token>` — the only way in for anyone
who isn't the owner. Opening it mints a `visitor` (+ secret) and shows the
**personal-link page**; the visitor's own link is also under `/s/`
(`/s/<personal_token>`) and serves the artifact in place (see §6.3).

### 5.6 Audit log (in v1)

Every meaningful action on an artifact leaves an append-only row. Written in the
same transaction as the action where practical (a failed write doesn't produce
a "write" row; failures do where they're interesting, e.g. `auth_denied`).
Stored in `artifacts.db`, owner-readable only, never exposed on the public
origin.

```sql
CREATE TABLE events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          INTEGER NOT NULL,          -- unix ms
  artifact_id TEXT,                      -- null for install-level events
  kind        TEXT NOT NULL,
  actor       TEXT NOT NULL,             -- owner | agent | visitor | anon | system
  visitor_id  TEXT,                      -- when actor is a visitor (nullable)
  share_id    TEXT,                      -- when a link is involved (nullable)
  ip_hash     TEXT,                      -- sha256(ip + salt) for share.redeem/auth.denied only
  detail      TEXT                       -- small JSON, never secrets or doc bodies
);
CREATE INDEX events_artifact_ts ON events (artifact_id, ts DESC);
CREATE INDEX events_kind_ts     ON events (kind, ts DESC);
```

Kinds (closed list; adding one is a schema change):

| Kind | When | `detail` fields (examples) |
|---|---|---|
| `artifact.create` | publish version 1 | `{slug, version, bytes}` |
| `artifact.publish_version` | new version | `{version, bytes, note}` |
| `artifact.update` | metadata change | `{fields: ["title","slug"]}` (no bodies) |
| `artifact.unpublish` / `artifact.delete` | status/delete | `{versions_deleted, docs_deleted}` |
| `data.write` | owner or visitor PUT/PATCH | `{collection, doc_id, bytes, visitor_id?}` — no body |
| `data.delete` | doc delete | `{collection, doc_id, visitor_id?}` |
| `data.reset` | reset collection/all | `{collection?, docs_deleted}` |
| `share.create` / `share.revoke` | link lifecycle | `{share_id, expires_at, label?}` (never token) |
| `share.redeem` | share link `/s/<share_token>` opened | `{share_id, visitor_id}` |
| `owner.signin` | one-time owner code exchanged at `/o/<code>` | `{slug}` |
| `visitor.create` / `visitor.revoke` | mint/revoke identity | `{visitor_id, share_id?, reason?}` |
| `auth.denied` | bad/missing session, bad share/personal token, revoked link | `{path, reason}` — never the secret itself |
| `config.change` | admin token/limits/settings changed (optional) | `{fields}` |

Rules:
- Secrets are never written: no share tokens, no visitor secrets, no admin
  token, no cookies. `detail` holds ids/counts/sizes only.
- Doc **bodies** are never in `detail` (an audit log must not duplicate data);
  `data.write` records the doc id so the owner can find it.
- Client IP: stored only for `auth.denied` and `share.redeem`, truncated/hashed
  (`ip_hash` column), behind a config flag `audit.record_ip` (default on for
  owner self-hosted; off -> omit).
- Retention: `audit.retention_days` default 365; rows pruned daily by the
  sweeper, and a hard cap of 1,000,000 rows. Artifact delete keeps its rows
  (with `artifact_id` still present) so the trail survives; owner can purge all
  from Settings.
- Read API: `GET /admin/v1/events?artifact_id=&kind=&actor=&since=&until=&limit=&cursor=`
  and the per-artifact convenience route
  `GET /admin/v1/artifacts/{id}/events?limit=100&cursor=` → newest first,
  cursor-paged, `{items:[{id,ts,kind,actor,visitor_id,share_id,detail}], next}`.
  `GET /admin/v1/events.csv` (v2 optional) for export.
- Desktop: a dedicated **Audit** tab in the Artifacts page (§10) plus the
  last-N events on each artifact's overview.

---

## 6. Access, identity, data scoping

### 6.1 Principals

| Principal | How authenticated | Sees |
|---|---|---|
| Owner | Hermes web login via the owner bridge (`/login` → `/plugins/hermes-artifacts/owner-bridge` → `/o/<code>` → owner cookie); desktop page via `plugin_api.py`; agent tools via admin token | everything, all artifacts |
| Agent tool | `ARTIFACTS_ADMIN_TOKEN` | same as owner (it acts for the owner) |
| Visitor | opened a share link → personal URL `/s/<personal_token>` → `art_sess` cookie | that artifact's common + own per-user data; never other visitors' |
| (deferred) Signed-in viewer | Hermes account / magic link | per §16 |

There is no anonymous principal. An artifact is **owner-only until a share link
is created**: `/a/<slug>/` without a session redirects to Hermes login (owner
sign-in, §6.3); the viewer API returns 401; unknown or invalid tokens get a 404
page with no artifact details, so slugs can't be probed.

### 6.2 Data scoping: common vs per-user

**There is no access policy and no read/write permissions.** Anyone who can open
the artifact can call the data API; the artifact's own code decides whether it
uses data at all. Scoping is chosen by *how the artifact is made* — the SDK
exposes two stores with identical methods:

| Store | Who sees the docs | Example use |
|---|---|---|
| `window.artifacts.db` (common) | one shared set per artifact, for every visitor and the owner | a shared vote tally, a guestbook, a signup list |
| `window.artifacts.myDb` (per-user) | the visitor who wrote them and the owner; never other visitors | "my drafts", "my checklist", a saved personal profile |

- Common docs live in collections as written. Per-user docs live in the same
  artifact's database but carry `_visitor: <id>`: artifactd stamps it on every
  `myDb` write (never trusting the client), forces `_visitor == me.visitor_id`
  into every `myDb` read/find/list for visitors, and verifies ownership on
  update/delete.
- The owner and admin API see both stores in full (per-user docs with their
  visitor id attached) and can reset either — all common data, one visitor's
  personal data, or everything.
- If an artifact never calls `db`/`myDb`, nothing is stored. Static artifacts
  need no configuration; the API simply does nothing.
- Quotas, rate limits and `_visitor` stamping still apply to both stores.

### 6.3 Owner sign-in (via Hermes) and the personal link

**Owner access: Hermes login bridge.** `GET /a/<slug>/` is the owner URL. Without a
valid owner cookie it redirects to Hermes's login; the gateway verifies the owner
and hands back a one-time code:

1. No valid owner `art_sess` → `302 https://eris.csy.wtf/login?next=/plugins/hermes-artifacts/owner-bridge%3Fslug%3D<slug>`.
   Hermes's login accepts only same-origin paths and rejects `/api/*`, hence the
   `/plugins/hermes-artifacts/*` alias that the Caddy edge rewrites to the
   plugin's `/api/plugins/hermes-artifacts/*` router.
2. After Hermes authenticates the browser (password/provider login, or an
   existing Hermes session), it returns to the bridge. The bridge, running
   inside Hermes's authenticated web server, calls
   `POST /admin/v1/artifacts/{slug}/owner-codes` and redirects the browser to
   `https://eris-artifacts.csy.wtf/o/<code>`.
3. `GET /o/<code>`: artifactd consumes the one-time code (120 s TTL, single use),
   sets the signed owner `art_sess` cookie (30 days) and redirects to `/a/<slug>/`.
4. A visitor cookie hitting `/a/<slug>/` is served the page (no redirect). A
   visitor with no cookie at `/a/<slug>/` is sent through Hermes login — their
   normal entry point is their personal `/s/<token>` link.

The desktop page's "Open in browser (owner preview)" uses the same `/o/<code>`
exchange (`POST /admin/v1/artifacts/{id}/preview-token`), so there is no
reusable `?owner=` token in URLs.

**The personal link (visitor secret) lives at `/s/<token>`.** No accounts. One URL
space, two token kinds, told apart by hash lookup (both are 256-bit random
tokens; share ids `shr_…` stay admin-only and never appear in URLs):

1. Owner shares `https://eris-artifacts.csy.wtf/s/<share_token>`.
2. Visitor opens it. artifactd creates a `visitor` row (new `vis_…` id, 32-byte
   random secret, hash stored) and serves the "Your personal link is ready"
   page: the personal URL `https://eris-artifacts.csy.wtf/s/<personal_token>`
   with a Copy button and a Continue button. No cookie is set and nothing
   redirects — the personal URL is the credential.
3. `GET /s/<personal_token>`: artifactd resolves the visitor secret, sets or
   refreshes the `art_sess` cookie and serves the artifact HTML directly **at
   that URL**. It never redirects to `/a/<slug>/`: the visitor stays on
   `/s/<personal_token>`, so bookmarking it or opening it on another device
   gives back the same visitor identity and data.
4. The page's SDK calls still go to `/a/<slug>/api/…` on the same origin, so the
   cookie authenticates them.

Consequences, stated plainly on the personal-link page:
- Anyone who has the personal URL **is** that visitor — it's a bearer
  credential. Leaking it hands over the data. (Owner can revoke the visitor or
  the parent link in the admin UI.)
- Clearing cookies / losing the URL loses access to that visitor's data (no
  accounts = no recovery). The owner can still see and reset it.
- Revoking or expiring the parent share link invalidates every visitor minted
  from it; an individual visitor can also be revoked on its own.

**Cookie.** Host-only `art_sess` on `eris-artifacts.csy.wtf` (HttpOnly, SameSite=Lax,
Secure, Path=/), signed payload `{role, artifact_id, link_id?, visitor_id?, exp}`.
Owner cookie TTL 30 days; visitor cookie 365 days, re-minted on each
`/s/<personal_token>` visit.

**CSRF.** Artifact API accepts state-changing requests only with a same-origin
`Origin`/`Referer` match or a custom `X-Artifact-Client: sdk` header. No CORS.

**Secrets.** Tokens never appear in the HTML. Share-link tokens and visitor
secrets are 32 bytes base64url, hashed at rest, revocable, optionally expiring
(no expiry is the default). `Referrer-Policy: no-referrer` on every response so
`/s/<token>` never leaks to third-party CDNs the artifact loads.

### 6.4 Access resolution (pseudocode)

```
principal = owner   if owner_sess
          = visitor (valid art_sess with visitor_id)
          = none -> /a/<slug>/ redirects to Hermes login; API -> 401;
                    /s/<unknown token> -> 404 (no artifact details)

# no read/write permission layer — every authenticated principal may use both stores

store = "common"   for /api/db/…   and the SDK's db
      = "visitor"  for /api/my/…   and the SDK's myDb

on read/find/list of store "visitor":
    if principal != owner:  filter += {"_visitor": me.visitor_id}
on write to store "visitor":
    doc["_visitor"] = me.visitor_id        # stamped, never trusted from client
    on update/delete: target must already have _visitor == me.visitor_id
```

Admin token = owner, sees both stores and every visitor's docs; only accepted
from the plugin's own IPs/namespace (never from the public origin's viewer routes).

---

## 7. HTTP API

### 7.1 Admin API (`artifactd`, origin `eris-artifacts.csy.wtf` path `/admin/v1/*`, or internal port)

Requires `Authorization: Bearer <ARTIFACTS_ADMIN_TOKEN>`. Never exposed to the
public Caddy route (route `/admin/*` restricted to Docker network / loopback).

| Method + path | Purpose |
|---|---|
| `POST /admin/v1/artifacts` | create + publish version 1: `{title, slug?, html (base64/path), note?}` → artifact (owner-only; no sharing yet) |
| `GET /admin/v1/artifacts` | list (summary: id, slug, title, status, version, updated_at, shares/visitors/docs counts) |
| `GET /admin/v1/artifacts/{id}` | full metadata + versions + usage |
| `POST /admin/v1/artifacts/{id}/versions` | publish new version: `{html, note?}` → `{version, url}` (url is always the slug URL) |
| `PATCH /admin/v1/artifacts/{id}` | update title, description, slug, status |
| `DELETE /admin/v1/artifacts/{id}` | hard delete artifact + versions + docs (returns counts) |
| `POST /admin/v1/artifacts/{id}/shares` | `{expires_in_seconds?, label?}` → `{url, token, id, expires_at}` (expires_at null = never; the default) |
| `GET /admin/v1/artifacts/{id}/shares` | list links (never the token) |
| `DELETE /admin/v1/shares/{share_id}` | revoke (and every visitor minted from it) |
| `GET /admin/v1/artifacts/{id}/visitors` | visitors: `{id, link_id, created_at, last_seen_at, revoked_at, docs}` — never secrets |
| `DELETE /admin/v1/visitors/{visitor_id}` | revoke one visitor (their data stays until deleted/reset) |
| `GET /admin/v1/artifacts/{id}/db` | collections + counts + bytes (both stores) |
| `GET /admin/v1/artifacts/{id}/db/{scope}/{collection}` | paginated documents, `scope` = `common` \| `user`; `user` accepts `?visitor_id=` |
| `POST /admin/v1/artifacts/{id}/db/{scope}/{collection}:find` | `{filter, sort, limit, skip, visitor_id?}` → same dialect as §5.4 |
| `GET/PUT/DELETE /admin/v1/artifacts/{id}/db/{scope}/{collection}/{doc}` | admin CRUD (`visitor_id` required for `user` writes) |
| `POST /admin/v1/artifacts/{id}/db:reset` | `{scope?, collection?, visitor_id?}` — drop all, one collection, or one visitor's docs |
| `GET /admin/v1/events` | audit log, newest first: `?artifact_id=&kind=&actor=&since=&until=&limit=&cursor=` |
| `GET /admin/v1/artifacts/{id}/events` | that artifact's audit rows (`limit=&cursor=`) |

### 7.2 Viewer runtime API (origin `eris-artifacts.csy.wtf`, `/a/<slug>/…`)

| Method + path | Purpose |
|---|---|
| `GET /a/{slug}/` | owner URL: latest version HTML, SDK bootstrapped (see §8). No version URLs: always the current version. Owner cookie → serve; visitor cookie → serve; no session → `302` to Hermes login (`/login?next=/plugins/hermes-artifacts/owner-bridge?slug=<slug>`) |
| `GET /o/{code}` | exchange a one-time owner sign-in code (120 s, single use) for the owner cookie → `302 /a/{slug}/` |
| `GET /sdk/artifacts.js` | SDK, cacheable, versioned |
| `GET /a/{slug}/api/me` | `{slug, version, visitor_id?}` |
| `GET /a/{slug}/api/db/{collection}` | prefix list: `?prefix=&limit=50&cursor=&include=meta|body` |
| `POST /a/{slug}/api/db/{collection}:find` | query: body `{filter, sort, limit, skip, include}` per §5.4 → `{items, next}` |
| `POST /a/{slug}/api/db/{collection}:count` | `{filter}` → `{count}` |
| `GET /a/{slug}/api/db/{collection}/{doc}` | get doc → `{id, body, rev, updated_at}` or 404 |
| `PUT /a/{slug}/api/db/{collection}/{doc}` | create/replace: body is JSON; optional `If-Match: rev` |
| `PATCH /a/{slug}/api/db/{collection}/{doc}` | shallow merge top-level keys (object bodies only) |
| `DELETE /a/{slug}/api/db/{collection}/{doc}` | delete |
| `POST /a/{slug}/api/db/{collection}:bulk` | v2: `{puts:[…], deletes:[…]}` one transaction |
| `GET /a/{slug}/api/db/{collection}:watch` | **v2** SSE for changes |
| `GET /s/{token}` | dual-purpose by hash lookup. Share token → mint visitor → "Your personal link is ready" page showing `/s/<personal_token>` (Copy + Continue), no cookie, no redirect. Personal token → resolve visitor → set/refresh `art_sess` → serve the artifact HTML in place at `/s/<token>` (never redirects to `/a/<slug>/`) |

**Two stores, same routes.** Every `/a/{slug}/api/db/…` route exists verbatim
under `/a/{slug}/api/my/…` for the visitor-scoped store (`my`). `db` = common
data, `my` = per-visitor data; artifactd decides `_visitor` handling from that
path prefix (never from the body). For the owner, `my` reads across all
visitors unless filtered.

Response envelope: success is the bare JSON object; error is
`{"error": {"code": "...", "message": "..."}}` with proper status. Error codes:
`invalid`, `unauthorized`, `forbidden`, `not_found`, `conflict`, `payload_too_large`,
`rate_limited`, `quota_exceeded`, `unavailable`, `internal`.

### 7.3 Limits & quotas

| Limit | Default | Configurable |
|---|---|---|
| HTML file size | 2 MB | per artifact override? no (v1) |
| Versions kept | unlimited | — |
| Max docs per artifact | 10,000 | admin setting |
| Max doc size | 256 KB | — |
| Max total bytes per artifact | 50 MB | admin setting |
| Viewer requests | 60/min/IP, 600/min/artifact (visitor) | yes |
| Write requests | 30/min/IP, 300/min/artifact | yes |
| Admin API rate | 300/min | — |
| Share links per artifact | 50 | — |
| Visitors per artifact | 2,000 | admin setting |

---

## 8. Artifact runtime (JS SDK)

Published HTML is unchanged except artifactd injects **one** script tag before
`</head>` (or at end of body if no head):

```html
<script src="/sdk/artifacts.js" data-slug="…"></script>
```

(Alternative considered: inline bootstrap script. External file keeps HTML
byte-identical in storage and lets the SDK be updated/cached. HTML stays
self-contained apart from this injected tag; it must tolerate being an opaque
file too. The tag is **not** deferred: it sits in `<head>` and blocks parsing
just long enough that the page's own inline scripts can use
`window.artifacts` immediately — with `defer`, a page script at the end of
`<body>` would run before the SDK and see `undefined`.)

SDK surface:

```js
window.artifacts = {
  ready: Promise<Artifact>,

  // on the resolved object:
  // { slug, title, version, me: { visitor_id? } }
  // db   = common store (every visitor sees the same docs)
  // myDb = per-user store (docs scoped to this visitor; owner sees all)
  // both expose the identical methods:
  db: {
    async get(collection, id)                  // -> {id, body, rev, updated_at} | null
    async put(collection, id, body, opts?)     // opts: {rev?} ; -> {id, rev, updated_at}
    async patch(collection, id, body)          // shallow merge; -> {id, rev, updated_at}
    async del(collection, id)                  // -> {ok:true}
    async list(collection, opts?)              // prefix list: {prefix?, limit?, cursor?, include?}
                                               // -> {items, next}
    async find(collection, filter?, opts?)     // Mongo-style filter object (§5.4)
                                               // opts: {sort?, limit?, skip?, include?}
                                               // -> {items, next}
    async count(collection, filter?)           // -> {count}
    // v2: subscribe(collection, cb) -> unsubscribe
  },
  myDb: { /* same as db */ }
}
```

- `db.*` calls `/a/{slug}/api/db/…`; `myDb.*` calls `/a/{slug}/api/my/…` — two
  thin wrappers over the same request code.
- Calls are `fetch` with `credentials: 'same-origin'` and header
  `X-Artifact-Client: sdk`, JSON bodies.
- On `403/404/409/429` reject with `Error` carrying `.code`, `.status`, `.retryAfterMs`.
- If `window.artifacts` is already defined, don't override (allows tests).

**Draft vs published.** Inline `::preview` and desktop preview-pane files keep
working exactly as today: sandboxed, no storage, no SDK. Storage exists only
for *published* artifacts. (Optional v2: a preview pane "published" overlay
could point the iframe at `eris-artifacts.csy.wtf/a/<slug>/…`.)

---

## 9. Agent tools

All publish-related work is an explicit tool call. No hooks auto-publish.

### `artifact_publish`
Input: `path` (absolute or cwd-relative HTML file, `index.html` if a dir?),
`title`, `slug?`, `note?`. Behavior: reads file, calls admin API
create; returns `{id, slug, url, version}`. The artifact is **owner-only** until
`artifact_share` is called. Error surface: validation, slug conflict, size cap,
service down.

### `artifact_update`
Input: `id` (or `slug`), and any of `path` (→ new version), `title`,
`description`, `slug`, `note`.
Two operations under one tool, clearly reported: **new version** vs
**metadata only**.

### `artifact_share`
Input: `id`, `expires_in?` (e.g. `"7d"`, `"24h"`; omitted = no expiry, the
default), `label?`. Returns `{share_url, expires_at, share_id}`. Tell the user:
anyone who opens it gets their own personal link (`/s/<personal_token>`);
revoking ends all of them.

### `artifact_revoke_share`
Input: `share_id`. Returns confirmation (also revokes every visitor minted).

### `artifact_list`
Input: `include_unpublished?`. Returns table of slug, title, status, version,
updated, URL, share-link count, visitor count, doc count.

### `artifact_delete`
Input: `id`, `confirm: true`. Deletes artifact, all versions, all documents.

### `artifact_data` (owner convenience; v1 optional)
`artifact_data(id, scope: common|user, op: list_collections | list | get | put | delete | reset, ...)`
so the agent can inspect/fix an artifact's data without the admin UI. Admin
page is primary; this is for debugging.

Tool descriptions carry the URL pattern and note that published artifacts get
`window.artifacts.db` (common data) and `window.artifacts.myDb` (per-visitor
data) if the page's HTML uses them.

**Skill**: a small skill (shipped in repo, optionally registered) tells the
agent: publish only when asked; keep pages self-contained; how to use
`window.artifacts.db` / `myDb`; that nothing is shared until `artifact_share`.

---

## 10. Desktop admin page

`desktop/plugin.js` (unified package; Hermes plugin SDK).

Registrations:
- `ROUTES_AREA` → `/artifacts` (page)
- `SIDEBAR_NAV_AREA` → label "Artifacts", codicon `package` (or `archive`)
- `PALETTE_AREA` → "Open Artifacts"
- optional `WORKSPACE_PAGE_HEADER_AREA` action "Refresh"

Data via `ctx.rest('/…')` → `/api/plugins/hermes-artifacts/…` → artifactd admin.
UI components from `ui.*` (tables, buttons, dialogs, toasts, tabs) so it
matches the app.

Layout:
- **Left list**: artifacts with title, slug, sharing badge (owner-only /
  1 share link / N share links / N visitors), version, updated. Search. "Open"
  (browser, as owner) and copy-URL actions.
- **Detail: Overview** — title/description, URL, current version,
  versions list (version, date, bytes, note — record only, no per-version
  URLs; restore deferred), "publish new version"
  (file picker from workspace / drag? file must be read server-side).
- **Detail: Sharing** — "Not shared — only you can open it" banner until a
  link exists. Share links table: label, created, expires (or "never"),
  uses, visitors, last used, copy URL (only at creation), revoke. "Create link"
  form (expiry presets never/24h/7d/30d/custom — default never, label).
  Visitors table: id, source link, created, last seen, doc count, revoke,
  "reset their data". (No roles, no access policy — link = access.)
- **Detail: Data** — two sections: **Common** (`db`) and **Per-visitor**
  (`myDb`) with collections, counts/sizes; visitor filter (All / specific
  visitor) on the per-visitor side; document table (id, rev, visitor, updated,
  size); JSON viewer/editor (validated before save); single-doc delete;
  reset choices: common only / one visitor's / everything (typed-confirm).
  Export JSON / import JSON (v2 optional).
- **Detail: Activity** — last 10 audit events for this artifact, "view all"
  jumps to the Audit tab filtered to it.
- **Audit tab** (top-level in the Artifacts page, not per-artifact) — full log:
  table of time, artifact, kind, actor (owner/agent/visitor/anon), visitor,
  share link, detail (expandable JSON); filters by artifact, kind, actor,
  date range; cursor pagination; "Purge all" (typed-confirm) in Settings.
- **Published preview**: "Open" launches the artifact in the system browser tab
  (`https://eris-artifacts.csy.wtf/a/<slug>/` with an owner short-lived token
  consumed into the cookie). No iframe in the admin page in v1; no CSP
  `frame-ancestors` needed.

Owner UX note: the page's data view/edit should **not** embed artifact HTML
directly; published previews open in a browser tab (§16.8).

---

## 11. Security model & threats

| Threat | Mitigation |
|---|---|
| Artifact JS steals Hermes cookies / calls gateway admin API | Separate origin `eris-artifacts.csy.wtf`; gateway cookies host-only to `eris.csy.wtf`; Caddy never proxies that host to gateway; no parent-domain cookies (`.csy.wtf` never set for Hermes). |
| XSS in admin UI via title/description/JSON | React escaping; JSON viewer as text; no raw HTML rendering in admin page. |
| CSRF against artifact API | SameSite=Lax cookie + require same-origin `Origin` on writes; no CORS. |
| Share token guessing/leak | 256-bit tokens, hashed at rest, no expiry by default (optional expiry), revocable, counters. Token in URL leaks via referrer → `Referrer-Policy: no-referrer` on `/s/*` and all artifact responses. |
| Visitor personal URL (`/s/<token>`) leaked or shared | It is a bearer credential by design; stated on the personal-link page. 256-bit secret, hashed at rest, revocable individually or via parent link, expires with the link. Never logged; redacted from access logs; `no-referrer` so CDNs don't see it. |
| Visitor data read by another visitor | `_visitor` is stamped server-side on write and force-injected into every read/find/list filter; client-supplied `_visitor` is ignored/rejected; update/delete verify ownership before acting. |
| Untrusted HTML exfiltrating its own artifact data | That is its own data; the API is scoped per artifact (no cross-artifact queries) and link possession is the only gate. |
| Resource abuse from shared pages | Per-IP + per-artifact rate limits; doc/collection/byte quotas; request body caps; SQLite busy timeout + single writer thread. |
| Prompt injection from artifact data into agent | Data comes back to agent only through explicit `artifact_data` calls; mark it untrusted in tool description; never treat doc bodies as instructions. |
| Admin token in repo/HTML/config | Secret env only; admin routes not reachable from public origin (Caddy blocks `/admin/*`; artifactd binds admin on internal listener 9131 and viewer on 9132, or checks header + IP). |
| Path traversal | Strict regex on slug, collection, doc_id; ids resolved via DB lookup only. |
| Version deletion errors | Versions immutable; delete is all-or-nothing transaction. |
| `file://`/dependency confusion in previews | Published HTML must be single-file; no relative assets (consistent with preview contract). External CDNs allowed (document that they must be HTTPS). |

Recommended headers on `eris-artifacts.csy.wtf`:
`Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`,
`Strict-Transport-Security`, `Cache-Control: no-store` on API and on
`/a/*` HTML (HTML may change), long cache on `/sdk/*`.
CSP for artifact pages: permissive for scripts/styles/CDN since artifacts are
user content; `frame-ancestors 'none'` (the admin page opens previews in a
browser tab, not an iframe — §16.8).

---

## 12. Lifecycle

- **Publish** (create): status `published`, version 1.
- **Re-publish**: new immutable version; `current_version` moves. Only the
  current version is served — old versions are kept as records, not URLs.
- **Unpublish/archive** (`status: unpublished`): `/a/<slug>/` returns 410-style
  "not published" page; data kept; owner can re-publish.
- **Delete**: hard delete artifact, versions (content store GC when sha unused),
  documents, share links; audit rows are kept (retention in §5.6).
- **Delete retention**: content store files referenced only by deleted
  artifacts are removed immediately.

---

## 13. Non-functional requirements

- Single-user scale: < 500 artifacts, < 10⁴ docs each; artifactd must run
  comfortably in < 100 MB RSS beyond SQLite page cache.
- SQLite in WAL mode; `synchronous=NORMAL`; one writer (serialize with a lock);
  reads concurrent.
- Backups: copy `artifacts.db` + `contents/` directory (scripts in README).
- Logging: structured line logs; no tokens; request id.
- Tests: unit tests for store, data scoping (`db` vs `myDb`), audit events,
  SDK-served HTML; integration
  with a temp SQLite file; security tests for cross-origin/CSRF/slug validation;
  manual e2e: publish → open URL in browser → write doc via SDK → admin page
  sees it → reset.

---

## 14. Deployment (eris.csy.wtf)

- `artifactd` container in the existing Hermes compose/Docker setup:
  - internal admin listener `:9131`, public viewer listener `:9132`
  - volume `/opt/data/artifacts` (SQLite + contents/)
- `artifactd` runs in its own container on the same Docker bridge as the Hermes
  container; the admin listener (`:9131`) is reachable only as
  `http://artifactd:9131` from Hermes, never published outside the bridge.
  Viewer listens on `:9132`.
- Caddy: `eris-artifacts.csy.wtf` → `reverse_proxy artifactd:9132`. Reachable
  **tailnet only for now**; opening it to the internet later is a Caddy/ACL
  change, no app change.
- Caddy (Hermes site, `eris.csy.wtf`): one alias route is required for owner
  sign-in, because Hermes's `/login?next=` accepts only same-origin paths and
  rejects `/api/*`:
  `/plugins/hermes-artifacts/*` → rewrite `/api{uri}` → the Hermes web server.
  It lands on the plugin's authenticated `owner-bridge` route.
- Env: `ARTIFACTS_ADMIN_TOKEN` (long random), `ARTIFACTS_COOKIE_SECRET`,
  `ARTIFACTS_BASE_URL=http://artifactd:9131`,
  `ARTIFACTS_PUBLIC_ORIGIN=https://eris-artifacts.csy.wtf`, `ARTIFACTS_DATA_DIR=/data`.
  Optional: `ARTIFACTS_HERMES_ORIGIN` (default derived: `eris-artifacts.<domain>`
  → `eris.<domain>`).
- Images: every push to `main` builds `ghcr.io/csywtf/hermes-artifacts:<sha>`;
  the server runs the image matching the plugin commit in
  `/opt/data/plugins/hermes-artifacts` and rolls back if `/health` fails on
  either port. Ship with: push → CI passes → `hermes plugins update hermes-artifacts`.
- DNS: `eris-artifacts.csy.wtf` A/AAAA record or Caddy DNS challenge (depends on how
  `eris.csy.wtf` is set up).
- Hermes `.env`: `ARTIFACTS_ADMIN_TOKEN`, `ARTIFACTS_BASE_URL`, `ARTIFACTS_COOKIE_SECRET`.
- Restart gateway after enabling plugin / changing env.

---

## 15. Milestones

**M0 — spec** (this doc, questions resolved).

**M1 — publish + serve + store (v0.1)**
- artifactd: schema, admin API (create/list/get/versions/patch/delete, db
  admin CRUD + `:find` + reset, events), audit log writes + read API, viewer
  API (page, /a/<slug>/, SDK get/put/patch/del/list/find/count), MontyDB store
  wiring, static SDK, owner-only serving (Hermes-login owner bridge → `/o/<code>` cookie; no public access at all),
  cookie session, no share links yet.
- Hermes plugin: `artifact_publish`, `artifact_update`, `artifact_list`,
  `artifact_delete`; `plugin_api.py` proxy.
- Desktop page: list + overview + data viewer/editor + "not shared" state +
  Audit tab.
- Caddy route, Dockerfile, README.
- E2E verified with a real artifact using `window.artifacts.db`.

**M2 — sharing + per-user data**
- share links as the only way to share (create/revoke/optional-expiry/redeem);
  every redemption mints a visitor + personal link (`/s/<token>`, served in place) + personal-link page;
  visitor-scoped `myDb` enforcement (`_visitor` stamping + filter injection);
  visitors list/revoke in admin; rate limits; quota enforcement.

**M3 — quality of life**
- version history view (records only, still no version URLs), publish-new-version from workspace file in desktop
  page, data export/import, SSE watch + SDK `subscribe`, preview-pane publish
  action, `artifact_data` tool.
- optional: "ask" endpoint (artifact→agent gated turn) — separate decision.

---

## 16. Decisions

All questions resolved; nothing open for v1.

1. **Hostname** — `eris-artifacts.csy.wtf` (per-instance subdomain, so another
   Hermes instance can have its own).
2. **Exposure** — tailnet only for now.
3. **Owners** — one bucket per Hermes install (not per profile).
4. **Share-link expiry** — default is no expiry; expiry is optional.
5. **Slug** — title-derived slug with a uniqueness suffix.
6. **Signed-in viewers** — deferred. No durable login; clearing cookies and
   losing the personal link loses access; the owner keeps the data.
7. **Per-visitor UX** — the personal link is a first-class `/s/<token>` URL that
   serves the page in place (no redirect to `/a/<slug>/`); it works on a second
   device and is the bookmark. Both share tokens and personal tokens are 256-bit
   random; share ids (`shr_…`) never appear in URLs.
8. **Preview of a published page** — opens in a browser tab (no admin iframe
   in v1; CSP `frame-ancestors` not needed).
9. **Versions** — no version URLs. The slug URL always serves the current
   version; old versions are kept as records only (no per-version serving), so
   a data-format change can never be paired with a stale page.
10. **Data policy** — removed entirely. No read/write permissions; link = access.
    The artifact's own code decides whether it uses a store, and it picks
    `db` (common) vs `myDb` (per-user) per collection as it's written.
11. **External scripts/CDNs** — allowed (HTTPS) on published pages.
12. **Version retention** — keep all versions (records) forever.
13. **Admin page reach** — Desktop only in v1; phone/Webapp later.
14. **Agent `ask` capability** — deferred (separate decision later).
15. **Storage location** — `/opt/data/artifacts` on the server.
16. **Filter engine** — MontyDB (pinned) with the bounded JSON filter dialect
    (§5.4); fallback is a `json_extract` compiler behind the same API.

---

## Appendix A — Admin API shapes (examples)

```jsonc
// POST /admin/v1/artifacts
{
  "title": "Home server snapshot",
  "slug": "server-snapshot",
  "html_base64": "PCFkb2N0eXBlIGh0bWw+…"
}
// -> 201
{
  "id": "art_7qk2…", "slug": "server-snapshot", "url": "https://eris-artifacts.csy.wtf/a/server-snapshot/",
  "version": 1, "created_at": 1766…     // owner-only until a share link exists
}

// POST /admin/v1/artifacts/{id}/versions
{"html_base64": "…", "note": "refresh numbers"}
// -> 200 {"version": 2, "url": "https://eris-artifacts.csy.wtf/a/server-snapshot/", "bytes": 5798}

// POST /admin/v1/artifacts/{id}/shares
{"label": "for Bijou"}                      // optional "expires_in_seconds"; omitted = never expires
// -> 201 {"id": "shr_…", "url": "https://eris-artifacts.csy.wtf/s/<share_token>", "expires_at": null}
//      opening the URL mints a visitor → "Your personal link is ready" page with
//      https://eris-artifacts.csy.wtf/s/<personal_token> (Copy + Continue). That personal URL
//      serves the artifact in place; /s/<token> tells share tokens from personal tokens by hash lookup.
```

## Appendix B — SDK usage sketch

```html
<script src="/sdk/artifacts.js"></script>
<script>
(async () => {
  const a = await window.artifacts.ready;
  const open = await a.db.find("tasks", {done: false, priority: {$gte: 2}},
                               {sort: [{due: 1}], limit: 50, include: "body"});
  render(open.items);
  document.querySelector("#yes").onclick = async () => {
    const cur = await a.db.get("votes", "budget-2027") ?? {body: {yes: 0, no: 0}, rev: 0};
    await a.db.put("votes", "budget-2027",
      {yes: cur.body.yes + 1, no: cur.body.no},
      {rev: cur.rev});          // conflict -> retry
  };
})();
</script>
```

## Appendix C — Related prior art / constraints from the survey

- spacesheep's model: published pages with a hosted service, comments, versions;
  not self-hostable — this plugin is the self-hosted equivalent for artifacts.
- `artifact-relay` (catalog plugin): plugin + separate service, bearer token,
  publish/read HTML — validates the sidecar pattern.
- Hermes `::preview` iframe is `sandbox="allow-scripts"` (opaque origin) — no
  storage in previews; published artifacts are normal pages on their own origin.
- Desktop plugin SDK: route + sidebar nav + `ctx.rest` + `plugin_api.py`; the
  backend namespace is shared with the web dashboard.
- `data-hermes-send` / `window.hermes.send`: chat-widget back-channel (500-char
  cap, 1/s) — unrelated to published pages but conceptually the cousin of the
  deferred "ask" capability.
```
