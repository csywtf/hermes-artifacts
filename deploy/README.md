# Deploying artifactd

1. Put the two secrets in the Hermes `.env` (never commit them):
   ```sh
   openssl rand -hex 32   # -> ARTIFACTS_ADMIN_TOKEN
   openssl rand -hex 32   # -> ARTIFACTS_COOKIE_SECRET
   ```
2. On the Docker host, clone this repo and add `deploy/docker-compose.snippet.yml`
   as an `artifactd` service to the existing Hermes compose file. The service
   uses `network_mode: host` like the Hermes gateway: viewer on `0.0.0.0:9132`,
   admin on `127.0.0.1:9131` (so Hermes reaches it at `http://127.0.0.1:9131`).
   Create `/opt/data/artifacts` first (owned by uid 10001 in the container:
   `sudo mkdir -p /opt/data/artifacts && sudo chown 10001:10001 /opt/data/artifacts`).
3. `docker compose up -d artifactd`
4. Add `deploy/Caddyfile.snippet` to Caddy's config and reload Caddy.
   Only port 9132 is proxied; 9131 stays on loopback.
5. In Hermes's env set `ARTIFACTS_ADMIN_TOKEN=<the same admin token>`
   (`ARTIFACTS_BASE_URL` defaults to `http://127.0.0.1:9131`).
6. Install the plugin: `hermes plugins install csywtf/hermes-artifacts --enable`
   and restart the gateway so the tools and the Desktop "Artifacts" page load.

Health checks:
- `curl http://127.0.0.1:9132/health` (viewer) — via Caddy: `https://eris-artifacts.csy.wtf/health`
- `curl http://127.0.0.1:9131/health` (admin, internal only)
