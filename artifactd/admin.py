"""Admin app: bearer-protected control plane (/admin/v1/*) on the internal port."""

from __future__ import annotations

import base64
import json
import time
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from .auth import owner_session_token
from .datastore import ConflictError, DataError, QuotaError
from .errors import ApiError, error_response


def _b64(value: Any, field: str) -> bytes:
    if not isinstance(value, str):
        raise ApiError("invalid", f"{field} must be a base64 string")
    try:
        return base64.b64decode(value, validate=True)
    except Exception:
        raise ApiError("invalid", f"{field} is not valid base64") from None


def create_admin_app(svc) -> FastAPI:
    app = FastAPI(title="artifactd-admin", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.svc = svc
    cfg = svc.cfg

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

    def admin_auth(request: Request) -> None:
        ok, _ = svc.limiter.allow("admin", 300)
        if not ok:
            raise ApiError("rate_limited", "admin API rate limit exceeded")
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            raise ApiError("unauthorized", "missing bearer token")
        token = header[len("Bearer "):].strip()
        import hmac

        if not hmac.compare_digest(token.encode(), cfg.admin_token.encode()):
            raise ApiError("unauthorized", "invalid bearer token")

    auth = Depends(admin_auth)

    async def json_body(request: Request) -> Any:
        raw = await request.body()
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raise ApiError("invalid", "body is not valid JSON") from None

    def _record(art_id, kind, detail=None, visitor_id=None, share_id=None):
        svc.store.record_event(art_id, kind, "owner", detail, visitor_id=visitor_id, share_id=share_id)

    # ---- health --------------------------------------------------------
    @app.get("/health")
    def health():
        return {"ok": True}

    # ---- artifacts -----------------------------------------------------
    @app.post("/admin/v1/artifacts", status_code=201, dependencies=[auth])
    async def create_artifact(request: Request):
        body = await json_body(request)
        if not isinstance(body, dict):
            raise ApiError("invalid", "body must be a JSON object")
        raw_html = body.get("html_base64", body.get("html"))
        html = _b64(raw_html, "html") if isinstance(raw_html, str) else b""
        art = svc.store.create_artifact(
            title=body.get("title"),
            html=html,
            slug=body.get("slug"),
            description=body.get("description", "") or "",
            note=body.get("note"),
        )
        art["version"] = 1
        return art

    @app.get("/admin/v1/artifacts", dependencies=[auth])
    def list_artifacts():
        items = svc.store.list_artifacts()
        for a in items:
            a["docs"] = sum(svc.data.collection_doc_counts(a["id"]).values())
        return {"items": items}

    @app.get("/admin/v1/artifacts/{art_id}", dependencies=[auth])
    def get_artifact(art_id: str):
        counts = svc.data.collection_doc_counts(art_id) if True else {}
        try:
            art = svc.store.get_artifact(art_id)
        except ApiError:
            raise
        docs = sum(counts.values())
        full = svc.store.get_artifact_full(art["id"], doc_counts=docs)
        full["collections"] = svc.data.list_collections(art["id"])
        return full

    @app.post("/admin/v1/artifacts/{art_id}/versions", dependencies=[auth])
    async def publish_version(art_id: str, request: Request):
        body = await json_body(request)
        if not isinstance(body, dict):
            raise ApiError("invalid", "body must be a JSON object")
        raw_html = body.get("html_base64", body.get("html"))
        html = _b64(raw_html, "html")
        art = svc.store.publish_version(art_id, html, note=body.get("note"))
        return {"version": art["version"], "url": art["url"]}

    @app.patch("/admin/v1/artifacts/{art_id}", dependencies=[auth])
    async def patch_artifact(art_id: str, request: Request):
        body = await json_body(request)
        if not isinstance(body, dict):
            raise ApiError("invalid", "body must be a JSON object")
        fields = {k: body[k] for k in ("title", "description", "slug", "status") if k in body}
        if not fields:
            raise ApiError("invalid", "no updatable fields supplied")
        return svc.store.update_artifact(art_id, fields)

    @app.delete("/admin/v1/artifacts/{art_id}", dependencies=[auth])
    def delete_artifact(art_id: str):
        art = svc.store.get_artifact(art_id)
        docs_deleted = svc.data.drop_artifact(art["id"])
        return svc.store.delete_artifact(art["id"], docs_deleted=docs_deleted)

    @app.post("/admin/v1/artifacts/{art_id}/preview-token", dependencies=[auth])
    def preview_token(art_id: str):
        art = svc.store.get_artifact(art_id)
        token = owner_session_token(cfg.cookie_secret, cfg.owner_session_seconds)
        return {
            "url": f"{cfg.public_origin}/a/{art['slug']}/?owner={token}",
            "expires_in": cfg.owner_session_seconds,
        }

    # ---- shares --------------------------------------------------------
    @app.post("/admin/v1/artifacts/{art_id}/shares", status_code=201, dependencies=[auth])
    async def create_share(art_id: str, request: Request):
        body = await json_body(request)
        if not isinstance(body, dict):
            raise ApiError("invalid", "body must be a JSON object")
        return svc.store.create_share(
            art_id, expires_in_seconds=body.get("expires_in_seconds"), label=body.get("label")
        )

    @app.get("/admin/v1/artifacts/{art_id}/shares", dependencies=[auth])
    def list_shares(art_id: str):
        return {"items": svc.store.list_shares(art_id)}

    @app.delete("/admin/v1/shares/{share_id}", dependencies=[auth])
    def revoke_share(share_id: str):
        return svc.store.revoke_share(share_id)

    # ---- visitors ------------------------------------------------------
    @app.get("/admin/v1/artifacts/{art_id}/visitors", dependencies=[auth])
    def list_visitors(art_id: str):
        visitors = svc.store.list_visitors(art_id)
        doc_counts = svc.data.visitor_doc_counts(art_id, iter(visitors))
        for v in visitors:
            v["docs"] = doc_counts.get(v["id"], 0)
        return {"items": visitors}

    @app.delete("/admin/v1/visitors/{visitor_id}", dependencies=[auth])
    def revoke_visitor(visitor_id: str):
        return svc.store.revoke_visitor(visitor_id)

    # ---- data ----------------------------------------------------------
    @app.get("/admin/v1/artifacts/{art_id}/db", dependencies=[auth])
    def db_overview(art_id: str):
        art = svc.store.get_artifact(art_id)
        return svc.data.collection_stats(art["id"])

    @app.post("/admin/v1/artifacts/{art_id}/db:reset", dependencies=[auth])
    async def db_reset(art_id: str, request: Request):
        body = await json_body(request)
        if not isinstance(body, dict):
            raise ApiError("invalid", "body must be a JSON object")
        art = svc.store.get_artifact(art_id)
        scope = body.get("scope")
        if scope is not None and scope not in ("common", "user"):
            raise ApiError("invalid", "scope must be common or user")
        collection = body.get("collection")
        visitor_id = body.get("visitor_id")
        if visitor_id is not None and scope != "user":
            raise ApiError("invalid", "visitor_id only applies to scope=user")
        if visitor_id is not None and visitor_id != "owner":
            v = svc.store.visitor_by_id(visitor_id)
            if v is None or v["artifact_id"] != art["id"]:
                raise ApiError("not_found", "visitor not found")
        deleted = svc.data.reset(art["id"], scope=scope, collection=collection, visitor_id=visitor_id)
        _record(art["id"], "data.reset", {"collection": collection, "scope": scope, "visitor_id": visitor_id, "docs_deleted": deleted}, visitor_id=visitor_id)
        return {"ok": True, "docs_deleted": deleted}

    @app.get("/admin/v1/artifacts/{art_id}/db/{scope}/{collection}", dependencies=[auth])
    def admin_list_docs(art_id: str, scope: str, collection: str, request: Request):
        if scope not in ("common", "user"):
            raise ApiError("invalid", "scope must be common or user")
        art = svc.store.get_artifact(art_id)
        qp = request.query_params
        try:
            limit = int(qp.get("limit") or 50)
        except ValueError:
            raise ApiError("invalid", "limit must be an integer") from None
        if not 1 <= limit <= cfg.max_limit:
            raise ApiError("invalid", f"limit must be 1..{cfg.max_limit}")
        include = qp.get("include")
        if include is not None and include not in ("meta", "body"):
            raise ApiError("invalid", "include must be meta or body")
        return svc.data.list_docs(
            art["id"], scope, collection,
            prefix=qp.get("prefix") or "",
            limit=limit,
            cursor=qp.get("cursor") or None,
            include=include,
            visitor_id=qp.get("visitor_id") or None,
        )

    @app.post("/admin/v1/artifacts/{art_id}/db/{scope}/{collection}:find", dependencies=[auth])
    async def admin_find(art_id: str, scope: str, collection: str, request: Request):
        if scope not in ("common", "user"):
            raise ApiError("invalid", "scope must be common or user")
        art = svc.store.get_artifact(art_id)
        body = await json_body(request)
        if not isinstance(body, dict):
            raise ApiError("invalid", "body must be a JSON object")
        limit = body.get("limit", 50)
        if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= cfg.max_limit):
            raise ApiError("invalid", f"limit must be 1..{cfg.max_limit}")
        skip = body.get("skip", 0)
        if isinstance(skip, bool) or not isinstance(skip, int) or not (0 <= skip <= 10_000):
            raise ApiError("invalid", "skip must be 0..10000")
        include = body.get("include")
        if include is not None and include not in ("meta", "body"):
            raise ApiError("invalid", "include must be meta or body")
        return svc.data.find(
            art["id"], scope, collection,
            filter_obj=body.get("filter"), sort=body.get("sort"), limit=limit, skip=skip,
            include=include, visitor_id=body.get("visitor_id") or None,
        )

    @app.get("/admin/v1/artifacts/{art_id}/db/{scope}/{collection}/{doc}", dependencies=[auth])
    def admin_get_doc(art_id: str, scope: str, collection: str, doc: str, request: Request):
        if scope not in ("common", "user"):
            raise ApiError("invalid", "scope must be common or user")
        art = svc.store.get_artifact(art_id)
        out = svc.data.get(art["id"], scope, collection, doc, visitor_id=request.query_params.get("visitor_id") or None)
        if out is None:
            raise ApiError("not_found", "document not found")
        return out

    @app.put("/admin/v1/artifacts/{art_id}/db/{scope}/{collection}/{doc}", dependencies=[auth])
    async def admin_put_doc(art_id: str, scope: str, collection: str, doc: str, request: Request):
        if scope not in ("common", "user"):
            raise ApiError("invalid", "scope must be common or user")
        art = svc.store.get_artifact(art_id)
        vid = request.query_params.get("visitor_id") or None
        if scope == "user":
            if not vid:
                raise ApiError("invalid", "visitor_id is required for user-scope writes")
            if vid != "owner":
                v = svc.store.visitor_by_id(vid)
                if v is None or v["artifact_id"] != art["id"]:
                    raise ApiError("not_found", "visitor not found")
        raw = await request.body()
        try:
            body = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            raise ApiError("invalid", "body is not valid JSON") from None
        res = svc.data.put(art["id"], scope, collection, doc, body, visitor_id=vid, expected_rev=_if_match(request))
        if body is None:
            _record(art["id"], "data.delete", {"collection": collection, "doc_id": doc, **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
            return {"ok": True}
        _record(art["id"], "data.write", {"collection": collection, "doc_id": doc, "bytes": len(raw), **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
        return res

    @app.delete("/admin/v1/artifacts/{art_id}/db/{scope}/{collection}/{doc}", dependencies=[auth])
    def admin_delete_doc(art_id: str, scope: str, collection: str, doc: str, request: Request):
        if scope not in ("common", "user"):
            raise ApiError("invalid", "scope must be common or user")
        art = svc.store.get_artifact(art_id)
        vid = request.query_params.get("visitor_id") or None
        if scope == "user" and not vid:
            raise ApiError("invalid", "visitor_id is required for user-scope deletes")
        existed = svc.data.delete(art["id"], scope, collection, doc, visitor_id=vid)
        if not existed:
            raise ApiError("not_found", "document not found")
        _record(art["id"], "data.delete", {"collection": collection, "doc_id": doc, **({"visitor_id": vid} if vid else {})}, visitor_id=vid)
        return {"ok": True}

    # ---- audit ---------------------------------------------------------
    @app.get("/admin/v1/events", dependencies=[auth])
    def list_events(request: Request):
        qp = request.query_params

        def _opt_int(name: str) -> int | None:
            raw = qp.get(name)
            if raw is None or raw == "":
                return None
            try:
                return int(raw)
            except ValueError:
                raise ApiError("invalid", f"{name} must be an integer") from None

        return svc.store.list_events(
            artifact_id=qp.get("artifact_id") or None,
            kind=qp.get("kind") or None,
            actor=qp.get("actor") or None,
            since=_opt_int("since"),
            until=_opt_int("until"),
            limit=_opt_int("limit") or 100,
            cursor=_opt_int("cursor"),
        )

    @app.get("/admin/v1/artifacts/{art_id}/events", dependencies=[auth])
    def artifact_events(art_id: str, request: Request):
        art = svc.store.get_artifact(art_id)
        qp = request.query_params
        try:
            limit = int(qp.get("limit") or 100)
            cursor = int(qp.get("cursor")) if qp.get("cursor") else None
        except ValueError:
            raise ApiError("invalid", "limit and cursor must be integers") from None
        return svc.store.list_events(artifact_id=art["id"], limit=limit, cursor=cursor)

    @app.delete("/admin/v1/events", dependencies=[auth])
    def purge_events():
        return {"ok": True, "deleted": svc.store.purge_events()}

    return app


def _if_match(request: Request) -> int | None:
    raw = request.headers.get("if-match")
    if raw is None:
        return None
    raw = raw.strip().strip('"')
    try:
        return int(raw)
    except ValueError:
        raise ApiError("invalid", "If-Match must be a document rev integer") from None
