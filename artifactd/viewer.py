"""Viewer app: public origin routes (/a/<slug>/, /s/<token>, /sdk/artifacts.js)."""

from __future__ import annotations

import json
import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .auth import COOKIE_NAME, hash_ip, owner_session_token, verify_payload, visitor_session_token
from .datastore import ConflictError, DataError, QuotaError
from .errors import ApiError, error_response
from .serve import error_page, inject_sdk, personal_page

STATIC_DIR = Path(__file__).parent / "static"


@dataclass
class Session:
    role: str  # "owner" | "visitor"
    artifact: dict[str, Any]
    visitor_id: str | None = None
    link_id: str | None = None


def client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _ip_hash(svc, request: Request) -> str | None:
    if not svc.cfg.audit_record_ip:
        return None
    return hash_ip(client_ip(request), svc.cfg.cookie_secret)


def _set_cookie(response: Response, svc, token: str, max_age: int | None = None) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=max_age or svc.cfg.visitor_session_seconds,
        httponly=True,
        secure=svc.cfg.cookie_secure,
        samesite="lax",
        path="/",
    )


def _page_headers() -> dict[str, str]:
    return {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "frame-ancestors 'none'",
    }


def _not_found_html() -> HTMLResponse:
    return HTMLResponse(
        error_page("Not found", "This artifact doesn't exist or you don't have access to it."),
        status_code=404,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def create_viewer_app(svc) -> FastAPI:
    app = FastAPI(title="artifactd-viewer", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.svc = svc

    @app.exception_handler(ApiError)
    async def _api_error(_request, exc: ApiError):
        return error_response(exc)

    @app.exception_handler(DataError)
    async def _data_error(_request, exc: DataError):
        return error_response(ApiError("invalid", str(exc)))

    @app.exception_handler(ConflictError)
    async def _conflict(_request, exc: ConflictError):
        return JSONResponse(
            {"error": {"code": "conflict", "message": f"rev conflict (current rev {exc.current_rev})", "current_rev": exc.current_rev}},
            status_code=409,
        )

    @app.exception_handler(QuotaError)
    async def _quota(_request, exc: QuotaError):
        return error_response(ApiError("quota_exceeded", str(exc)))

    @app.exception_handler(Exception)
    async def _internal(_request, _exc: Exception):
        return error_response(ApiError("internal", "internal server error"))

    def _rate(request: Request, bucket: str, limit: int, window: int = 60) -> None:
        ok, retry = svc.limiter.allow(bucket, limit, window)
        if not ok:
            raise ApiError("rate_limited", f"rate limit exceeded; retry in {retry}s")

    def _resolve_session(request: Request, slug: str, touch: bool = True) -> Session:
        token = request.cookies.get(COOKIE_NAME)
        payload = verify_payload(token, svc.cfg.cookie_secret) if token else None
        art = svc.store.get_artifact(slug)  # raises not_found
        if payload is None:
            raise ApiError("unauthorized", "no session")
        if payload.get("role") == "owner":
            return Session("owner", art)
        if payload.get("role") == "visitor" and payload.get("artifact_id") == art["id"]:
            vid = payload.get("visitor_id")
            if isinstance(vid, str) and svc.store.visitor_secret_ok(vid, art["id"]):
                if touch:
                    svc.store.touch_visitor(vid)
                return Session("visitor", art, visitor_id=vid, link_id=payload.get("link_id"))
        raise ApiError("unauthorized", "no session")

    # ---- page + auth bootstrap -----------------------------------------
    def _artifact_page(art: dict[str, Any]) -> HTMLResponse:
        _art, _version, html = svc.store.current_html(art["id"])
        return HTMLResponse(content=inject_sdk(html, art["slug"]), headers=_page_headers())

    def _hermes_login_redirect(slug: str) -> RedirectResponse:
        """Send the browser to Hermes's login, which returns to the owner bridge for this slug."""
        from urllib.parse import quote

        next_path = f"/plugins/hermes-artifacts/owner-bridge?slug={quote(slug, safe='')}"
        target = f"{svc.cfg.hermes_login_origin()}/login?next={quote(next_path, safe='')}"
        return RedirectResponse(url=target, status_code=302)

    @app.get("/a/{slug}/", response_model=None)
    def page(slug: str, request: Request):
        """Owner URL. With a valid owner (or visitor) cookie: serve the page.

        No session: redirect to Hermes login (the bridge mints a one-time owner code
        that comes back to /o/<code>). Visitors normally stay on their /s/<token> link.
        """
        try:
            sess = _resolve_session(request, slug)
        except ApiError as exc:
            if exc.code == "not_found":
                return _not_found_html()
            svc.store.record_event(
                None, "auth.denied", "anon", {"path": "/a/", "reason": "no_session"}, ip_hash=_ip_hash(svc, request)
            )
            return _hermes_login_redirect(slug)
        if sess.artifact["status"] != "published":
            return _not_found_html()
        return _artifact_page(sess.artifact)

    @app.get("/o/{code}", response_model=None)
    def owner_code(code: str):
        """Exchange a one-time owner sign-in code for the owner cookie, then go to /a/<slug>/."""
        art = svc.store.consume_owner_code(code)
        if art is None:
            return HTMLResponse(
                error_page(
                    "Sign-in link not valid",
                    "This sign-in link is invalid, already used, or expired. Open the artifact page again to sign in.",
                ),
                status_code=404,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        token = owner_session_token(svc.cfg.cookie_secret, svc.cfg.owner_session_seconds)
        resp = RedirectResponse(url=f"/a/{art['slug']}/", status_code=302)
        _set_cookie(resp, svc, token, max_age=svc.cfg.owner_session_seconds)
        return resp

    @app.get("/s/{token}", response_model=None)
    def share_or_personal(token: str, request: Request):
        """One URL space for two token kinds, told apart by hash lookup:

        * personal token (visitor secret) -> serve the artifact right here at /s/<token>
          (the URL stays put: bookmarkable, works on other devices), refreshing the cookie.
        * share token -> mint a new visitor and show the personal-link page with the new
          /s/<personal-token> URL to copy and a Continue button. No cookie, no redirect.
        """
        vis = svc.store.resolve_visitor_token(token)
        if vis is not None:
            art = vis["artifact"]
            if art["status"] != "published":
                return _not_found_html()
            v = vis["visitor"]
            resp = _artifact_page(art)
            _set_cookie(
                resp, svc,
                visitor_session_token(svc.cfg.cookie_secret, art["id"], v["id"], v["share_id"], svc.cfg.visitor_session_seconds),
            )
            return resp
        try:
            info = svc.store.redeem_share(
                token,
                ip_hash=_ip_hash(svc, request),
                user_agent=request.headers.get("user-agent"),
            )
        except ApiError:
            # redeem_share's own audit row rolls back with its failed transaction; record it here.
            svc.store.record_event(
                None, "auth.denied", "anon", {"path": "/s/", "reason": "bad_or_revoked_link"},
                ip_hash=_ip_hash(svc, request),
            )
            return HTMLResponse(
                error_page("Link not available", "This share link is invalid, expired, or has been revoked."),
                status_code=404,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            )
        personal_url = f"{svc.cfg.public_origin}/s/{info['secret']}"
        return HTMLResponse(
            content=personal_page(info["title"], personal_url),
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/sdk/artifacts.js")
    def sdk_js():
        path = STATIC_DIR / "artifacts.js"
        data = path.read_bytes()
        return Response(
            content=data,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/")
    def root():
        return HTMLResponse(error_page("artifacts", "Nothing to see here."))

    # ---- session-guarded API -------------------------------------------
    def auth(request: Request, slug: str) -> Session:
        return _resolve_session(request, slug)

    @app.get("/a/{slug}/api/me")
    def me(slug: str, sess: Session = Depends(auth)):
        out: dict[str, Any] = {"slug": sess.artifact["slug"], "version": sess.artifact["current_version"]}
        if sess.visitor_id:
            out["visitor_id"] = sess.visitor_id
        return out

    OWNER_VISITOR = "owner"

    def _visitor_for(sess: Session, request: Request, *, write: bool) -> str | None:
        """Visitor id to pin this request to.

        Visitors are always pinned to themselves (the body can never choose).
        The owner acting in the page uses a fixed pseudo-visitor `owner` (no
        visitors row), or an explicit `?visitor_id=` to view a real visitor's data.
        """
        if sess.role == "visitor":
            return sess.visitor_id
        return request.query_params.get("visitor_id") or OWNER_VISITOR

    def _audit(svc_s, sess: Session, kind: str, detail: dict[str, Any], visitor_id: str | None = None) -> None:
        svc.store.record_event(
            sess.artifact["id"], kind, "owner" if sess.role == "owner" else "visitor", detail, visitor_id=visitor_id
        )

    async def _json_body(request: Request) -> Any:
        raw = await request.body()
        if not raw:
            raise ApiError("invalid", "JSON body required")
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise ApiError("invalid", "body is not valid JSON") from None

    def _maybe_rev(request: Request) -> int | None:
        raw = request.headers.get("if-match")
        if raw is None:
            raw = request.headers.get("x-if-rev")
        if raw is None:
            return None
        raw = raw.strip().strip('"')
        try:
            return int(raw)
        except ValueError:
            raise ApiError("invalid", "If-Match must be a document rev integer") from None

    def _inc(v: str | None) -> str | None:
        if v is None:
            return None
        if v not in ("meta", "body"):
            raise ApiError("invalid", "include must be meta or body")
        return v

    def make_data_router(scope: str, path_prefix: str):
        from fastapi import APIRouter

        r = APIRouter()

        @r.get(f"/a/{{slug}}/api/{path_prefix}/{{collection}}")
        def list_docs(slug: str, collection: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"read:{client_ip(request)}", 60)
            _rate(request, f"read-art:{sess.artifact['id']}", 600)
            vid = _visitor_for(sess, request, write=False)
            qp = request.query_params
            limit = _int_param(qp.get("limit"), 50, 1, svc.cfg.max_limit)
            include = _inc(qp.get("include"))
            return svc.data.list_docs(
                sess.artifact["id"], scope, collection,
                prefix=qp.get("prefix") or "", limit=limit, cursor=qp.get("cursor") or None,
                include=include, visitor_id=vid,
            )

        @r.post(f"/a/{{slug}}/api/{path_prefix}/{{collection}}:find")
        async def find_docs(slug: str, collection: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"read:{client_ip(request)}", 60)
            _rate(request, f"read-art:{sess.artifact['id']}", 600)
            vid = _visitor_for(sess, request, write=False)
            body = await _json_body(request)
            if not isinstance(body, dict):
                raise ApiError("invalid", "body must be a JSON object")
            limit = body.get("limit", 50)
            if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= svc.cfg.max_limit):
                raise ApiError("invalid", f"limit must be 1..{svc.cfg.max_limit}")
            skip = body.get("skip", 0)
            if isinstance(skip, bool) or not isinstance(skip, int) or not (0 <= skip <= 10_000):
                raise ApiError("invalid", "skip must be 0..10000")
            return svc.data.find(
                sess.artifact["id"], scope, collection,
                filter_obj=body.get("filter"), sort=body.get("sort"), limit=limit, skip=skip,
                include=_inc(body.get("include")), visitor_id=vid,
            )

        @r.post(f"/a/{{slug}}/api/{path_prefix}/{{collection}}:count")
        async def count_docs(slug: str, collection: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"read:{client_ip(request)}", 60)
            _rate(request, f"read-art:{sess.artifact['id']}", 600)
            vid = _visitor_for(sess, request, write=False)
            body = await _json_body(request)
            if not isinstance(body, dict):
                raise ApiError("invalid", "body must be a JSON object")
            return {"count": svc.data.count(sess.artifact["id"], scope, collection, body.get("filter"), visitor_id=vid)}

        @r.get(f"/a/{{slug}}/api/{path_prefix}/{{collection}}/{{doc}}")
        def get_doc(slug: str, collection: str, doc: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"read:{client_ip(request)}", 60)
            _rate(request, f"read-art:{sess.artifact['id']}", 600)
            vid = _visitor_for(sess, request, write=False)
            out = svc.data.get(sess.artifact["id"], scope, collection, doc, visitor_id=vid)
            if out is None:
                raise ApiError("not_found", "document not found")
            return out

        @r.put(f"/a/{{slug}}/api/{path_prefix}/{{collection}}/{{doc}}")
        async def put_doc(slug: str, collection: str, doc: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"write:{client_ip(request)}", 30)
            _rate(request, f"write-art:{sess.artifact['id']}", 300)
            vid = _visitor_for(sess, request, write=(scope == "user"))
            body = await _json_body(request)
            res = svc.data.put(
                sess.artifact["id"], scope, collection, doc, body, visitor_id=vid, expected_rev=_maybe_rev(request)
            )
            if body is None:
                _audit(svc, sess, "data.delete", {"collection": collection, "doc_id": doc, **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
                return {"ok": True}
            _audit(svc, sess, "data.write", {"collection": collection, "doc_id": doc, "bytes": _json_len(body), **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
            return res

        @r.patch(f"/a/{{slug}}/api/{path_prefix}/{{collection}}/{{doc}}")
        async def patch_doc(slug: str, collection: str, doc: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"write:{client_ip(request)}", 30)
            _rate(request, f"write-art:{sess.artifact['id']}", 300)
            vid = _visitor_for(sess, request, write=(scope == "user"))
            body = await _json_body(request)
            res = svc.data.patch(
                sess.artifact["id"], scope, collection, doc, body, visitor_id=vid, expected_rev=_maybe_rev(request)
            )
            _audit(svc, sess, "data.write", {"collection": collection, "doc_id": doc, "bytes": _json_len(body), **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
            return res

        @r.delete(f"/a/{{slug}}/api/{path_prefix}/{{collection}}/{{doc}}")
        def delete_doc(slug: str, collection: str, doc: str, request: Request, sess: Session = Depends(auth)):
            _rate(request, f"write:{client_ip(request)}", 30)
            _rate(request, f"write-art:{sess.artifact['id']}", 300)
            vid = _visitor_for(sess, request, write=(scope == "user"))
            existed = svc.data.delete(sess.artifact["id"], scope, collection, doc, visitor_id=vid)
            if not existed:
                raise ApiError("not_found", "document not found")
            _audit(svc, sess, "data.delete", {"collection": collection, "doc_id": doc, **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
            return {"ok": True}

        return r

    app.include_router(make_data_router("common", "db"))
    app.include_router(make_data_router("user", "my"))
    return app


def _int_param(raw: str | None, default: int, lo: int, hi: int) -> int:
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except ValueError:
        raise ApiError("invalid", "limit must be an integer") from None
    if val < lo or val > hi:
        raise ApiError("invalid", f"limit must be between {lo} and {hi}")
    return val


def _json_len(value: Any) -> int:
    try:
        return len(json.dumps(value, separators=(",", ":")).encode("utf-8"))
    except Exception:
        return 0
