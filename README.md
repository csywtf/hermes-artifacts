# hermes-artifacts

Self-hosted HTML artifacts for Hermes: publish single-file pages to your own `artifactd` service,
share them via revocable links with per-visitor identities, and give published pages a small
MongoDB-style document store (`window.artifacts.db` for common data, `.myDb` for per-visitor data).

One repo, three halves:

| Part | Where | What |
|---|---|---|
| `artifactd` service | `artifactd/` | FastAPI app: admin API (`:9131`, bearer) + viewer (`:9132`, behind Caddy at `eris-artifacts.csy.wtf`). SQLite metadata + MontyDB document store. |
| Hermes plugin | `plugin.yaml`, `__init__.py`, `tools.py`, `lib/`, `dashboard/` | Agent tools (`artifact_publish`, `artifact_update`, `artifact_list`, `artifact_delete`, `artifact_share`, `artifact_revoke_share`, `artifact_data`) and the Desktop backend proxy `/api/plugins/hermes-artifacts/`. |
| Desktop page | `desktop/plugin.js` | "Artifacts" page (sidebar + command palette): artifacts, overview/versions, sharing (links + visitors), data browser/editor with resets, activity, global audit log. |

Design: [`docs/SPEC.md`](docs/SPEC.md).

## Quick start (dev)

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest

# run locally (two listeners: admin 9131, viewer 9132)
ARTIFACTS_DATA_DIR=/tmp/artifacts-dev \
ARTIFACTS_ADMIN_TOKEN=dev-token \
ARTIFACTS_COOKIE_SECRET=dev-secret \
ARTIFACTS_PUBLIC_ORIGIN=http://127.0.0.1:9132 \
ARTIFACTS_COOKIE_SECURE=0 \
.venv/bin/python -m artifactd
```

## Install the Hermes plugin

```sh
hermes plugins install csywtf/hermes-artifacts --enable
# restart the gateway (new agent tools + dashboard plugin_api.py routes load at startup)
```

### Desktop page (second install, on the Mac app)

The Desktop app loads page plugins from **its own** `~/.hermes/desktop-plugins/`, not from the
remote backend's disk. Installing the agent half on the server does not put the page on the
Desktop; the app says the desktop half is "on the remote backend's disk" and points you at
**Install from Git**:

- Desktop → Settings → Capabilities → Plugins → Install from Git
  - repo: `https://github.com/csywtf/hermes-artifacts.git` (or `csywtf/hermes-artifacts`)
  - check the **Desktop** target so Electron clones `desktop/plugin.js` onto the Mac
  - when the agent half is already installed on the server, **Force** reinstall is required
    (the plugin folder exists) — it only replaces the halves, no data is lost
- The desktop half ships opt-in (package marker): toggle **Artifacts** on in the Plugins list
  once; the sidebar entry and command-palette "Open Artifacts" show up.

Because the install pins the reviewed commit, **any change to `desktop/plugin.js` needs the
Desktop half reinstalled** (same Install from Git flow; bump the version in `plugin.yaml` and
`dashboard/manifest.json` first — an update that leaves the version unchanged is skipped).
Changes to the Python side only need the server rollout + a gateway restart.

The plugin needs two settings in the Hermes env (`.env` / Settings → Plugins → Artifacts):

- `ARTIFACTS_ADMIN_TOKEN` — artifactd admin bearer token (tools are hidden when unset)
- `ARTIFACTS_BASE_URL` — artifactd admin URL on the shared Docker network (default `http://artifactd:9131`)

## Deploy artifactd

See [`deploy/README.md`](deploy/README.md) (`deploy/Dockerfile`, `docker-compose.snippet.yml`,
`Caddyfile.snippet`).

## How it fits together

- Artifacts are **owner-only** until `artifact_share` creates a link. The owner opens
  `/a/<slug>/` by signing in through Hermes (the gateway hands back a one-time code at `/o/<code>`
  that sets the owner cookie).
- Opening a share link `/s/<share_token>` mints a visitor and shows "your personal link" page with
  the visitor's own `/s/<personal_token>` URL to copy. That URL serves the page in place — it is
  the bookmark and works on other devices (no redirect to `/a/<slug>/`). `?k=` is gone.
- Published HTML is served with one injected `<script src="/sdk/artifacts.js" data-slug="...">` in
  `<head>`. The SDK exposes `window.artifacts.ready` plus `db` (common) and `myDb` (per-visitor)
  stores with `get/put/patch/del/list/find/count`.
- Filters are structured JSON objects in a bounded MongoDB dialect (`$eq $ne $gt $gte $lt $lte $in
  $nin $exists $not`, `$and/$or/$nor`); everything else is rejected before reaching the engine.
- Versions are immutable records; the slug URL always serves the current version (no version URLs).
- Every meaningful action writes an audit event (owner-readable, never contains bodies or secrets).

## Status

- Artifactd core, SDK, share links, visitor identities, document stores, audit: implemented with tests.
- Hermes plugin (tools + dashboard proxy + desktop page): implemented.
- Deployment (Docker/Caddy on the home server): files provided, not yet running.
