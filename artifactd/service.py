"""Shared service object: config + metadata store + document store."""

from __future__ import annotations

from .config import Config
from .datastore import MontyStore
from .db import init_db
from .ratelimit import RateLimiter
from .store import Store


class Service:
    def __init__(self, config: Config):
        self.cfg = config
        config.ensure_dirs()
        init_db(config.db_path)
        self.store = Store(config)
        self.data = MontyStore(config.monty_dir, config)
        self.limiter = RateLimiter()
