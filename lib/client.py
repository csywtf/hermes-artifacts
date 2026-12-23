"""Minimal artifactd admin API client (stdlib only, no third-party imports)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_BASE_URL = "http://artifactd:9131"


class ArtifactsError(Exception):
    def __init__(self, message: str, code: str = "internal", status: int = 0):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def setting(env_name: str, default: str = "") -> str:
    """Read a value from the active Hermes profile env, falling back to os.environ."""
    try:
        from agent.secret_scope import get_secret  # type: ignore

        value = get_secret(env_name, default)
        if value:
            return str(value)
    except Exception:
        pass
    return os.environ.get(env_name, default) or default


def configured() -> bool:
    return bool(setting("ARTIFACTS_ADMIN_TOKEN"))


class ArtifactsClient:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float = 30.0):
        self.base_url = (base_url or setting("ARTIFACTS_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.token = token if token is not None else setting("ARTIFACTS_ADMIN_TOKEN")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        hdrs = {"Accept": "application/json"}
        if self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                return json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            code, message = "internal", f"HTTP {exc.code}"
            try:
                payload = json.loads(raw.decode("utf-8"))
                err = payload.get("error") or {}
                code = err.get("code", code)
                message = err.get("message", message)
            except Exception:
                pass
            raise ArtifactsError(message, code, exc.code) from None
        except urllib.error.URLError as exc:
            raise ArtifactsError(f"artifactd is unreachable at {self.base_url}: {exc.reason}", "unavailable", 0) from None

    # convenience wrappers -------------------------------------------------
    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw):
        return self.request("POST", path, body=body, **kw)

    def put(self, path: str, body: Any = None, **kw):
        return self.request("PUT", path, body=body, **kw)

    def patch(self, path: str, body: Any = None, **kw):
        return self.request("PATCH", path, body=body, **kw)

    def delete(self, path: str, **kw):
        return self.request("DELETE", path, **kw)


def quote(value: str) -> str:
    return urllib.parse.quote(str(value), safe="")
