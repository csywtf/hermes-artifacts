"""Entry point: `python -m artifactd` runs the admin and viewer servers."""

from __future__ import annotations

import asyncio

import uvicorn

from .admin import create_admin_app
from .config import Config
from .service import Service
from .viewer import create_viewer_app


def build_apps(config: Config | None = None):
    cfg = config or Config.from_env()
    svc = Service(cfg)
    return cfg, create_admin_app(svc), create_viewer_app(svc)


def main() -> None:
    cfg, admin_app, viewer_app = build_apps()
    servers = [
        uvicorn.Server(uvicorn.Config(admin_app, host=cfg.admin_host, port=cfg.admin_port, log_level="info")),
        uvicorn.Server(uvicorn.Config(viewer_app, host=cfg.viewer_host, port=cfg.viewer_port, log_level="info")),
    ]

    async def _run():
        await asyncio.gather(*(s.serve() for s in servers))

    asyncio.run(_run())


if __name__ == "__main__":
    main()
