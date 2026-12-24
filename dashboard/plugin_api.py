"""Backend router for the hermes-artifacts Desktop page.

Mounted by the Hermes web server at ``/api/plugins/hermes-artifacts/``. It is a
thin, authenticated proxy to artifactd's admin API: the desktop page (and its
browser) never sees the admin token.

The host imports this file without package context, so this module is
self-contained (stdlib urllib only).
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

router = APIRouter()

DEFAULT_BASE_URL = "http://artifactd:9131"
MAX_HTML_BYTES = 2 * 1024 * 1024


def _setting(name: str, default: str = "") -> str:
    value = os.environ.get(name, "")
    if value:
        return value
    try:
        from agent.secret_scope import get_secret  # type: ignore

        return str(get_secret(name, default) or default)
    except Exception:
        return default


def _base_url() -> str:
    return _setting("ARTIFACTS_BASE_URL", DEFAULT_BASE_URL).rstrip("/")


def _token() -> str:
    return _setting("ARTIFACTS_ADMIN_TOKEN", "").strip()


class ProxyError(Exception):
    def __init__(self, code: str, message: str, status: int = 502):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _call(
    method: str,
    path: str,
    body: Any = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    token = _token()
    if not token:
        raise ProxyError("unavailable", "ARTIFACTS_ADMIN_TOKEN is not configured for this Hermes install", 503)
    url = _base_url() + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    hdrs = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        code, message, extra = "internal", f"HTTP {exc.code}", {}
        try:
            payload = json.loads(raw.decode("utf-8"))
            err = payload.get("error") or {}
            code = err.get("code", code)
            message = err.get("message", message)
            if "current_rev" in err:
                extra["current_rev"] = err["current_rev"]
        except Exception:
            pass
        raise ProxyHTTPError(code, message, exc.code, extra) from None
    except urllib.error.URLError as exc:
        raise ProxyError("unavailable", f"artifactd is unreachable at {_base_url()}: {exc.reason}", 503) from None


class ProxyHTTPError(ProxyError):
    def __init__(self, code: str, message: str, status: int, extra: dict[str, Any] | None = None):
        super().__init__(code, message, status)
        self.extra = extra or {}


def _err(exc: Exception) -> JSONResponse:
    if isinstance(exc, ProxyHTTPError):
        err = {"code": exc.code, "message": exc.message}
        err.update(exc.extra)
        return JSONResponse({"error": err}, status_code=exc.status)
    if isinstance(exc, ProxyError):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status)
    return JSONResponse({"error": {"code": "internal", "message": f"{type(exc).__name__}: {exc}"}}, status_code=500)


def q(value: Any) -> str:
    return urllib.parse.quote(str(value), safe="")


async def _body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ProxyError("invalid", "body is not valid JSON", 400) from None
    if not isinstance(data, dict):
        raise ProxyError("invalid", "body must be a JSON object", 400)
    return data


def _html_from(body: dict[str, Any]) -> str | None:
    """Resolve HTML bytes from either html_base64 or a server-side path."""
    b64 = body.get("html_base64")
    if isinstance(b64, str) and b64:
        return b64
    path = body.get("path")
    if isinstance(path, str) and path.strip():
        p = Path(path).expanduser()
        if not p.is_file():
            raise ProxyError("invalid", f"HTML file not found: {path}", 400)
        data = p.read_bytes()
        if len(data) > MAX_HTML_BYTES:
            raise ProxyError("payload_too_large", f"file larger than {MAX_HTML_BYTES} bytes", 413)
        return base64.b64encode(data).decode("ascii")
    return None


# ── config ────────────────────────────────────────────────────────────────

@router.get("/config")
def get_config():
    return {"base_url": _base_url(), "configured": bool(_token())}


# ── artifacts ─────────────────────────────────────────────────────────────

@router.get("/artifacts")
def list_artifacts():
    try:
        return _call("GET", "/admin/v1/artifacts")
    except Exception as exc:
        return _err(exc)


@router.post("/artifacts")
async def create_artifact(request: Request):
    try:
        body = await _body(request)
        html_b64 = _html_from(body)
        if not html_b64:
            raise ProxyError("invalid", "html_base64 or path is required", 400)
        payload: dict[str, Any] = {
            "title": body.get("title") or "Untitled artifact",
            "html": html_b64,
        }
        for k in ("slug", "description", "note"):
            if body.get(k):
                payload[k] = body[k]
        return _call("POST", "/admin/v1/artifacts", payload)
    except Exception as exc:
        return _err(exc)


@router.get("/artifacts/{art_id}")
def get_artifact(art_id: str):
    try:
        return _call("GET", f"/admin/v1/artifacts/{q(art_id)}")
    except Exception as exc:
        return _err(exc)


@router.post("/artifacts/{art_id}/versions")
async def publish_version(art_id: str, request: Request):
    try:
        body = await _body(request)
        html_b64 = _html_from(body)
        if not html_b64:
            raise ProxyError("invalid", "html_base64 or path is required", 400)
        return _call(
            "POST",
            f"/admin/v1/artifacts/{q(art_id)}/versions",
            {"html": html_b64, "note": body.get("note")},
        )
    except Exception as exc:
        return _err(exc)


@router.patch("/artifacts/{art_id}")
async def patch_artifact(art_id: str, request: Request):
    try:
        body = await _body(request)
        fields = {k: body[k] for k in ("title", "description", "slug", "status") if k in body}
        if not fields:
            raise ProxyError("invalid", "no updatable fields supplied", 400)
        return _call("PATCH", f"/admin/v1/artifacts/{q(art_id)}", fields)
    except Exception as exc:
        return _err(exc)


@router.delete("/artifacts/{art_id}")
def delete_artifact(art_id: str):
    try:
        return _call("DELETE", f"/admin/v1/artifacts/{q(art_id)}")
    except Exception as exc:
        return _err(exc)


@router.post("/artifacts/{art_id}/preview-token")
def preview_token(art_id: str):
    try:
        return _call("POST", f"/admin/v1/artifacts/{q(art_id)}/preview-token")
    except Exception as exc:
        return _err(exc)


@router.get("/owner-bridge")
def owner_bridge(slug: str = ""):
    """Hermes-authenticated owner sign-in bridge.

    Reached from https://<hermes>/login?next=/plugins/hermes-artifacts/owner-bridge?slug=<slug>
    (the web server's login only allows same-origin next paths, and the Caddy edge rewrites
    /plugins/hermes-artifacts/* to /api/plugins/hermes-artifacts/*). Hermes has verified the
    session by the time this runs; mint a single-use artifactd owner code and hand the browser
    over to artifactd's /o/<code>.
    """
    if not slug:
        return JSONResponse({"error": {"code": "invalid", "message": "slug is required"}}, status_code=400)
    try:
        res = _call("POST", f"/admin/v1/artifacts/{q(slug)}/owner-codes")
        return RedirectResponse(res["url"], status_code=302)
    except Exception as exc:
        return _err(exc)


# ── shares ────────────────────────────────────────────────────────────────

@router.get("/artifacts/{art_id}/shares")
def list_shares(art_id: str):
    try:
        return _call("GET", f"/admin/v1/artifacts/{q(art_id)}/shares")
    except Exception as exc:
        return _err(exc)


@router.post("/artifacts/{art_id}/shares")
async def create_share(art_id: str, request: Request):
    try:
        body = await _body(request)
        payload: dict[str, Any] = {}
        if body.get("expires_in_seconds") is not None:
            payload["expires_in_seconds"] = body["expires_in_seconds"]
        if body.get("label"):
            payload["label"] = body["label"]
        return _call("POST", f"/admin/v1/artifacts/{q(art_id)}/shares", payload)
    except Exception as exc:
        return _err(exc)


@router.delete("/shares/{share_id}")
def revoke_share(share_id: str):
    try:
        return _call("DELETE", f"/admin/v1/shares/{q(share_id)}")
    except Exception as exc:
        return _err(exc)


# ── visitors ──────────────────────────────────────────────────────────────

@router.get("/artifacts/{art_id}/visitors")
def list_visitors(art_id: str):
    try:
        return _call("GET", f"/admin/v1/artifacts/{q(art_id)}/visitors")
    except Exception as exc:
        return _err(exc)


@router.delete("/visitors/{visitor_id}")
def revoke_visitor(visitor_id: str):
    try:
        return _call("DELETE", f"/admin/v1/visitors/{q(visitor_id)}")
    except Exception as exc:
        return _err(exc)


# ── data ──────────────────────────────────────────────────────────────────

@router.get("/artifacts/{art_id}/db")
def db_overview(art_id: str):
    try:
        return _call("GET", f"/admin/v1/artifacts/{q(art_id)}/db")
    except Exception as exc:
        return _err(exc)


@router.post("/artifacts/{art_id}/db:reset")
async def db_reset(art_id: str, request: Request):
    try:
        body = await _body(request)
        payload = {k: body[k] for k in ("scope", "collection", "visitor_id") if body.get(k) is not None}
        return _call("POST", f"/admin/v1/artifacts/{q(art_id)}/db:reset", payload)
    except Exception as exc:
        return _err(exc)


@router.get("/artifacts/{art_id}/db/{scope}/{collection}")
def admin_list_docs(art_id: str, scope: str, collection: str, request: Request):
    try:
        qp = request.query_params
        return _call(
            "GET",
            f"/admin/v1/artifacts/{q(art_id)}/db/{q(scope)}/{q(collection)}",
            params={
                "prefix": qp.get("prefix"),
                "limit": qp.get("limit"),
                "cursor": qp.get("cursor"),
                "include": qp.get("include"),
                "visitor_id": qp.get("visitor_id"),
            },
        )
    except Exception as exc:
        return _err(exc)


@router.post("/artifacts/{art_id}/db/{scope}/{collection}:find")
async def admin_find(art_id: str, scope: str, collection: str, request: Request):
    try:
        body = await _body(request)
        return _call("POST", f"/admin/v1/artifacts/{q(art_id)}/db/{q(scope)}/{q(collection)}:find", body)
    except Exception as exc:
        return _err(exc)


@router.get("/artifacts/{art_id}/db/{scope}/{collection}/{doc}")
def admin_get_doc(art_id: str, scope: str, collection: str, doc: str, request: Request):
    try:
        return _call(
            "GET",
            f"/admin/v1/artifacts/{q(art_id)}/db/{q(scope)}/{q(collection)}/{q(doc)}",
            params={"visitor_id": request.query_params.get("visitor_id")},
        )
    except Exception as exc:
        return _err(exc)


@router.put("/artifacts/{art_id}/db/{scope}/{collection}/{doc}")
async def admin_put_doc(art_id: str, scope: str, collection: str, doc: str, request: Request):
    try:
        raw = await request.body()
        if not raw:
            raise ProxyError("invalid", "JSON body is required", 400)
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            raise ProxyError("invalid", "body is not valid JSON", 400) from None
        headers = {}
        if request.headers.get("if-match"):
            headers["If-Match"] = request.headers["if-match"]
        return _call(
            "PUT",
            f"/admin/v1/artifacts/{q(art_id)}/db/{q(scope)}/{q(collection)}/{q(doc)}",
            body,
            params={"visitor_id": request.query_params.get("visitor_id")},
            headers=headers,
        )
    except Exception as exc:
        return _err(exc)


@router.delete("/artifacts/{art_id}/db/{scope}/{collection}/{doc}")
def admin_delete_doc(art_id: str, scope: str, collection: str, doc: str, request: Request):
    try:
        return _call(
            "DELETE",
            f"/admin/v1/artifacts/{q(art_id)}/db/{q(scope)}/{q(collection)}/{q(doc)}",
            params={"visitor_id": request.query_params.get("visitor_id")},
        )
    except Exception as exc:
        return _err(exc)


# ── audit ─────────────────────────────────────────────────────────────────

@router.get("/events")
def list_events(request: Request):
    try:
        qp = request.query_params
        return _call(
            "GET",
            "/admin/v1/events",
            params={k: qp.get(k) for k in ("artifact_id", "kind", "actor", "since", "until", "limit", "cursor") if qp.get(k)},
        )
    except Exception as exc:
        return _err(exc)


@router.get("/artifacts/{art_id}/events")
def artifact_events(art_id: str, request: Request):
    try:
        qp = request.query_params
        return _call(
            "GET",
            f"/admin/v1/artifacts/{q(art_id)}/events",
            params={k: qp.get(k) for k in ("limit", "cursor") if qp.get(k)},
        )
    except Exception as exc:
        return _err(exc)


@router.delete("/events")
def purge_events():
    try:
        return _call("DELETE", "/admin/v1/events")
    except Exception as exc:
        return _err(exc)
