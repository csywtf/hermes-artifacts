"""Tiny in-process fixed-window rate limiter (single artifactd process)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict


class RateLimiter:
    def __init__(self) -> None:
        self._windows: dict[str, tuple[int, int]] = {}  # key -> (window_start, count)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = int(time.time())
        bucket = now // window_seconds
        with self._lock:
            start, count = self._windows.get(key, (bucket, 0))
            if start != bucket:
                start, count = bucket, 0
            if count >= limit:
                retry = (bucket + 1) * window_seconds - now
                return False, max(1, retry)
            self._windows[key] = (start, count + 1)
        return True, 0

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()
