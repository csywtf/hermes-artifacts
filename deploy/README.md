# Deploying artifactd

> **Production (the Hermes home server) is managed by the server itself — this file describes how it
> works there, plus what to do if you want to run it manually somewhere else.**
>
> On the home server the compose file, environment, ports and volumes are set by the server (changes
> to `deploy/docker-compose.snippet.yml` have no effect there). See "How the home server runs it" below.

## How the home server runs it

- **Image**: every push to `main` runs `.github/workflows/ci.yml` (tests, then a Docker build) and
  pushes `ghcr.io/csywtf/hermes-artifacts:<commit sha>`. Only commits pushed to `main` and built have
  an image.
- **Rollout**: the server checks every ~3 minutes which commit of the plugin is installed in
  `/opt/data/plugins/hermes-artifacts` and runs the matching image. To ship a change:
  push to `main` → wait for Actions to pass → run `hermes plugins update hermes-artifacts`.
- **Restart after plugin updates that change `dashboard/plugin_api.py`**: the gateway's
  `reload-plugins` path (what `hermes plugins update` triggers) refreshes agent tools and platform
  adapters but does **not** remount already-mounted `/api/plugins/<name>/` dashboard routes — the
  web server keeps serving the old module until it restarts. New agent tools are likewise
  "deferred: next session". So after updating, restart Hermes/gateway; startup re-imports the
  plugin API and picks up anything the update added.
- **Health gate**: `/health` must return 200 on **both** the admin (9131) and viewer (9132) ports, or
  the update is rolled back to the previous image and that commit is skipped. Push a fix as a new
  commit. Rollback covers code only, not data — keep database changes backwards compatible.
- **Runtime**: the container runs as uid `10001` with no Linux capabilities and stores data only in
  `/data` (outside `/opt/data`, so the Hermes container can't see the files).
- **Networking**: the Hermes container runs on its own Docker bridge (not host networking).
  `artifactd` runs in a separate container on that same bridge:
  - admin API: `http://artifactd:9131` (only on the Docker network, not published anywhere else)
  - viewer: `https://eris-artifacts.csy.wtf` via Caddy → artifactd viewer port 9132, tailnet only
  - `ARTIFACTS_BASE_URL=http://artifactd:9131` in `/opt/data/.env`
- **Secrets**: artifactd reads `ARTIFACTS_ADMIN_TOKEN` and `ARTIFACTS_COOKIE_SECRET` from
  `/opt/data/.env`; the server picks up changes within ~3 minutes. After changing either, the Hermes
  gateway needs a restart.
- **Owner sign-in**: `https://eris-artifacts.csy.wtf/a/<slug>/` without an owner cookie redirects to
  Hermes's login (`https://eris.csy.wtf/login?next=/plugins/hermes-artifacts/owner-bridge?slug=<slug>`).
  After login Hermes returns to the plugin's authenticated `owner-bridge` route, which mints a
  one-time artifactd owner code and redirects to `https://eris-artifacts.csy.wtf/o/<code>`; that
  exchange sets the owner cookie (30 days) and lands on `/a/<slug>/`.
  This needs one Caddy rule on the Hermes site (`eris.csy.wtf`): rewrite
  `/plugins/hermes-artifacts/*` → `/api{uri}` → the Hermes web server (see
  `deploy/Caddyfile.snippet`). Hermes's `/login?next=` only allows same-origin paths and rejects
  `/api/*`, which is why the alias exists.
  Visitors never use this: their personal link is `https://eris-artifacts.csy.wtf/s/<personal_token>`
  and serves the page in place.
- **Domain**: published pages run on a `csy.wtf` address (same site as Casey's other apps). Don't put
  untrusted HTML or scripts from the web into an artifact. Share links only open for people on the
  tailnet.
- **Public repo**: `csywtf/hermes-artifacts` is public, including its history. Never commit secrets,
  personal details or private content.
- **Data lives in the volume, not in the repo**: `/data/artifacts.db`, `/data/contents/`,
  `/data/montydb/`. Keep DB changes backwards compatible since rollback only covers code.
- **New environment variables**: the server sets env/ports/volumes, so ask Casey before adding a new
  variable the service needs.

## Running it manually (e.g. a new host)

1. Put the secrets in an env file (never commit them):
   ```sh
   openssl rand -hex 32   # -> ARTIFACTS_ADMIN_TOKEN
   openssl rand -hex 32   # -> ARTIFACTS_COOKIE_SECRET
   ```
   Also set `ARTIFACTS_PUBLIC_ORIGIN=https://eris-artifacts.csy.wtf`.
2. Attach `artifactd` to the **same user-defined Docker bridge network** as the Hermes gateway
   container so `http://artifactd:9131` resolves from Hermes (Docker's default bridge does not
   provide name resolution). `deploy/docker-compose.snippet.yml` is a starting point.
3. Prepare the data directory (container runs as uid 10001):
   ```sh
   sudo mkdir -p /srv/artifacts && sudo chown 10001:10001 /srv/artifacts
   ```
4. Build & run:
   ```sh
   docker compose --env-file /etc/hermes-artifacts.env -f deploy/docker-compose.snippet.yml up -d --build artifactd
   ```
5. Caddy: proxy `eris-artifacts.csy.wtf` → the viewer port (9132), and add the
   `/plugins/hermes-artifacts/*` → `/api/plugins/hermes-artifacts/*` alias on the Hermes site for
   owner sign-in — see `deploy/Caddyfile.snippet`. Only the viewer is proxied; admin 9131 stays on
   the Docker network.
6. In Hermes's env set `ARTIFACTS_ADMIN_TOKEN=<the same admin token>`; `ARTIFACTS_BASE_URL` defaults
   to `http://artifactd:9131`.
7. Restart the gateway so the tools and the Desktop "Artifacts" page load the setting.

Health checks:
- admin (inside the Docker network): `http://artifactd:9131/health` → `{"ok":true}`
- viewer: `http://<host>:9132/health` or `https://eris-artifacts.csy.wtf/health` → `{"ok":true}`
