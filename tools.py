"""Agent tools for hermes-artifacts (registered through ctx.register_tool)."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

try:  # normal package import (Hermes plugin loader)
    from .lib.client import ArtifactsClient, ArtifactsError, configured, quote
except ImportError:  # loaded as a bare top-level module by test tooling
    import os as _os
    import sys as _sys

    _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
    from lib.client import ArtifactsClient, ArtifactsError, configured, quote  # type: ignore

TOOLSET = "artifacts"
EMOJI = "🗂️"


def tool_error(message: str, code: str = "error") -> str:
    return json.dumps({"error": str(message), "code": code}, ensure_ascii=False)


def _ok(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _client() -> ArtifactsClient:
    return ArtifactsClient()


def _fail(exc: Exception) -> str:
    if isinstance(exc, ArtifactsError):
        return tool_error(exc.message, exc.code)
    return tool_error(f"{type(exc).__name__}: {exc}")


_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _title_from_html(html: bytes) -> str | None:
    try:
        text = html.decode("utf-8", errors="replace")
    except Exception:
        return None
    m = _TITLE_RE.search(text)
    if not m:
        return None
    title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(1))).strip()
    return title[:200] or None


def _read_html(path: str) -> bytes:
    p = Path(path).expanduser()
    if not p.is_file():
        raise ArtifactsError(f"HTML file not found: {path}", "invalid")
    return p.read_bytes()


_DURATION_RE = re.compile(r"^(\d+)\s*([smhdw])$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(value: Any) -> int | None:
    """'7d' / '24h' / '90m' / int seconds / None (= never) -> seconds or None."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ArtifactsError("expires_in must be a duration like '7d' or seconds", "invalid")
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower()
    if text in ("", "never", "none", "null"):
        return None
    m = _DURATION_RE.match(text)
    if not m:
        raise ArtifactsError(f"cannot parse duration {value!r}; use e.g. '7d', '24h', '30m', or seconds", "invalid")
    return int(m.group(1)) * _UNIT_SECONDS[m.group(2)]


# ── schemas ────────────────────────────────────────────────────────────────

ARTIFACT_PUBLISH_SCHEMA: dict[str, Any] = {
    "name": "artifact_publish",
    "description": (
        "Publish a single-file HTML artifact to the self-hosted artifactd service and get its URL. "
        "The artifact is OWNER-ONLY until you call artifact_share to create a share link. "
        "Published pages receive window.artifacts (db = common data, myDb = per-visitor data; "
        "MongoDB-style filter objects) automatically injected by artifactd. "
        "Use this when the user asks to publish/share a page; do not publish drafts unasked."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Path to the HTML file to publish (absolute or cwd-relative)."},
            "title": {"type": "string", "description": "Artifact title. Defaults to the page's <title>, then the filename."},
            "slug": {"type": "string", "description": "URL slug (lowercase letters, digits, hyphens). Defaults to a slug derived from the title."},
            "description": {"type": "string", "description": "Optional short description."},
            "note": {"type": "string", "description": "Optional version note."},
        },
        "required": ["path"],
    },
}

ARTIFACT_UPDATE_SCHEMA: dict[str, Any] = {
    "name": "artifact_update",
    "description": (
        "Update an existing artifact: publish a new version from an HTML file (path), and/or change "
        "its metadata (title, description, slug). Reports clearly whether a new version was published "
        "or only metadata changed. The slug URL always serves the newest version; old versions are "
        "kept as records but not served."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Artifact id or slug."},
            "path": {"type": "string", "description": "HTML file to publish as the new version."},
            "note": {"type": "string", "description": "Version note for a new version."},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "slug": {"type": "string"},
        },
        "required": ["id"],
    },
}

ARTIFACT_LIST_SCHEMA: dict[str, Any] = {
    "name": "artifact_list",
    "description": "List published artifacts (id, slug, title, status, current version, URL, counts).",
    "parameters": {"type": "object", "properties": {}},
}

ARTIFACT_DELETE_SCHEMA: dict[str, Any] = {
    "name": "artifact_delete",
    "description": "Permanently delete an artifact (all versions, share links, visitors, and its document data).",
    "parameters": {
        "type": "object",
        "properties": {"id": {"type": "string", "description": "Artifact id or slug."}},
        "required": ["id"],
    },
}

ARTIFACT_SHARE_SCHEMA: dict[str, Any] = {
    "name": "artifact_share",
    "description": (
        "Create a share link for an artifact. Anyone who opens the link gets their own personal "
        "/s/<personal_token> link and their own per-visitor data; revoking the link ends all of them. "
        "Default is NO expiry; pass expires_in ('7d', '24h', '30m') for temporary links."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Artifact id or slug."},
            "expires_in": {"type": "string", "description": "Optional expiry like '7d', '24h', '30m' (omit for no expiry)."},
            "label": {"type": "string", "description": "Optional note, e.g. 'for Bijou'."},
        },
        "required": ["id"],
    },
}

ARTIFACT_REVOKE_SHARE_SCHEMA: dict[str, Any] = {
    "name": "artifact_revoke_share",
    "description": "Revoke a share link (and every visitor identity minted from it).",
    "parameters": {
        "type": "object",
        "properties": {"share_id": {"type": "string", "description": "Share link id (shr_...)."}},
        "required": ["share_id"],
    },
}

ARTIFACT_DATA_SCHEMA: dict[str, Any] = {
    "name": "artifact_data",
    "description": (
        "Inspect or fix an artifact's document store for debugging (owners normally use the Desktop "
        "Artifacts page). scope=common for the shared `db` store, scope=user for the per-visitor "
        "`myDb` store (pass visitor_id to target one visitor). Ops: list_collections, list, get, "
        "put, delete, reset."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Artifact id or slug."},
            "op": {
                "type": "string",
                "enum": ["list_collections", "list", "get", "put", "delete", "reset"],
            },
            "scope": {"type": "string", "enum": ["common", "user"], "description": "Default common."},
            "collection": {"type": "string"},
            "doc": {"type": "string", "description": "Document id (get/put/delete)."},
            "body": {"description": "Document body for op=put (any JSON value)."},
            "visitor_id": {"type": "string", "description": "Target visitor for scope=user."},
            "limit": {"type": "integer"},
        },
        "required": ["id", "op"],
    },
}

TOOLS = (
    (ARTIFACT_PUBLISH_SCHEMA, "artifact_publish"),
    (ARTIFACT_UPDATE_SCHEMA, "artifact_update"),
    (ARTIFACT_LIST_SCHEMA, "artifact_list"),
    (ARTIFACT_DELETE_SCHEMA, "artifact_delete"),
    (ARTIFACT_SHARE_SCHEMA, "artifact_share"),
    (ARTIFACT_REVOKE_SHARE_SCHEMA, "artifact_revoke_share"),
    (ARTIFACT_DATA_SCHEMA, "artifact_data"),
)


# ── handlers ───────────────────────────────────────────────────────────────

def handle_publish(args: dict, **kw) -> str:
    try:
        path = args.get("path")
        if not isinstance(path, str) or not path.strip():
            return tool_error("path is required", "invalid")
        html = _read_html(path)
        title = args.get("title") or _title_from_html(html) or Path(path).stem
        payload: dict[str, Any] = {
            "title": title,
            "html": base64.b64encode(html).decode("ascii"),
        }
        if args.get("slug"):
            payload["slug"] = args["slug"]
        if args.get("description"):
            payload["description"] = args["description"]
        if args.get("note"):
            payload["note"] = args["note"]
        art = _client().post("/admin/v1/artifacts", payload)
        return _ok(
            {
                "id": art["id"],
                "slug": art["slug"],
                "title": art["title"],
                "version": 1,
                "url": art["url"],
                "visibility": "owner-only",
                "note": "Owner-only until artifact_share creates a link. View with the owner preview link from the Desktop Artifacts page.",
            }
        )
    except Exception as exc:
        return _fail(exc)


def handle_update(args: dict, **kw) -> str:
    try:
        art_id = args.get("id")
        if not isinstance(art_id, str) or not art_id.strip():
            return tool_error("id is required", "invalid")
        c = _client()
        out: dict[str, Any] = {"id": art_id}
        path = args.get("path")
        if path:
            html = _read_html(path)
            res = c.post(f"/admin/v1/artifacts/{quote(art_id)}/versions", {
                "html": base64.b64encode(html).decode("ascii"),
                "note": args.get("note"),
            })
            out["version"] = res["version"]
            out["url"] = res["url"]
            out["published_new_version"] = True
        meta = {k: args[k] for k in ("title", "description", "slug") if args.get(k) is not None}
        if meta:
            res = c.patch(f"/admin/v1/artifacts/{quote(art_id)}", meta)
            out["artifact"] = res
            out["metadata_updated"] = sorted(meta.keys())
        if "published_new_version" not in out and "metadata_updated" not in out:
            return tool_error("nothing to update: pass path (new version) and/or title/description/slug", "invalid")
        return _ok(out)
    except Exception as exc:
        return _fail(exc)


def handle_list(args: dict, **kw) -> str:
    try:
        data = _client().get("/admin/v1/artifacts")
        items = [
            {
                "id": a["id"],
                "slug": a["slug"],
                "title": a["title"],
                "status": a["status"],
                "current_version": a["current_version"],
                "url": a["url"],
                "shares": a.get("shares"),
                "visitors": a.get("visitors"),
                "docs": a.get("docs"),
                "updated_at": a["updated_at"],
            }
            for a in data.get("items", [])
        ]
        return _ok({"items": items, "count": len(items)})
    except Exception as exc:
        return _fail(exc)


def handle_delete(args: dict, **kw) -> str:
    try:
        art_id = args.get("id")
        if not isinstance(art_id, str) or not art_id.strip():
            return tool_error("id is required", "invalid")
        return _ok(_client().delete(f"/admin/v1/artifacts/{quote(art_id)}"))
    except Exception as exc:
        return _fail(exc)


def handle_share(args: dict, **kw) -> str:
    try:
        art_id = args.get("id")
        if not isinstance(art_id, str) or not art_id.strip():
            return tool_error("id is required", "invalid")
        seconds = parse_duration(args.get("expires_in"))
        payload: dict[str, Any] = {}
        if seconds is not None:
            payload["expires_in_seconds"] = seconds
        if args.get("label"):
            payload["label"] = args["label"]
        share = _client().post(f"/admin/v1/artifacts/{quote(art_id)}/shares", payload)
        return _ok(
            {
                "share_id": share["id"],
                "share_url": share["url"],
                "expires_at": share["expires_at"],
                "label": share.get("label"),
                "note": (
                    "Anyone who opens this link gets their own personal link (/s/<personal_token>) "
                    "that serves the artifact in place; each visitor's myDb data is separate. Revoke with artifact_revoke_share."
                ),
            }
        )
    except Exception as exc:
        return _fail(exc)


def handle_revoke_share(args: dict, **kw) -> str:
    try:
        share_id = args.get("share_id")
        if not isinstance(share_id, str) or not share_id.strip():
            return tool_error("share_id is required", "invalid")
        return _ok(_client().delete(f"/admin/v1/shares/{quote(share_id)}"))
    except Exception as exc:
        return _fail(exc)


def handle_data(args: dict, **kw) -> str:
    try:
        art_id = args.get("id")
        op = args.get("op")
        if not isinstance(art_id, str) or not art_id.strip():
            return tool_error("id is required", "invalid")
        scope = args.get("scope") or "common"
        if scope not in ("common", "user"):
            return tool_error("scope must be common or user", "invalid")
        c = _client()
        base = f"/admin/v1/artifacts/{quote(art_id)}"
        if op == "list_collections":
            return _ok(c.get(f"{base}/db"))
        if op == "list":
            coll = args.get("collection")
            if not coll:
                return tool_error("collection is required", "invalid")
            return _ok(
                c.get(
                    f"{base}/db/{scope}/{quote(coll)}",
                    params={"visitor_id": args.get("visitor_id"), "limit": args.get("limit")},
                )
            )
        if op == "get":
            coll, doc = args.get("collection"), args.get("doc")
            if not coll or not doc:
                return tool_error("collection and doc are required", "invalid")
            return _ok(c.get(f"{base}/db/{scope}/{quote(coll)}/{quote(doc)}", params={"visitor_id": args.get("visitor_id")}))
        if op == "put":
            coll, doc = args.get("collection"), args.get("doc")
            if not coll or not doc:
                return tool_error("collection and doc are required", "invalid")
            return _ok(
                c.put(
                    f"{base}/db/{scope}/{quote(coll)}/{quote(doc)}",
                    args.get("body"),
                    params={"visitor_id": args.get("visitor_id")},
                )
            )
        if op == "delete":
            coll, doc = args.get("collection"), args.get("doc")
            if not coll or not doc:
                return tool_error("collection and doc are required", "invalid")
            return _ok(
                c.delete(
                    f"{base}/db/{scope}/{quote(coll)}/{quote(doc)}",
                    params={"visitor_id": args.get("visitor_id")},
                )
            )
        if op == "reset":
            payload: dict[str, Any] = {"scope": scope}
            if args.get("collection"):
                payload["collection"] = args["collection"]
            if args.get("visitor_id"):
                payload["visitor_id"] = args["visitor_id"]
            return _ok(c.post(f"{base}/db:reset", payload))
        return tool_error("unknown op", "invalid")
    except Exception as exc:
        return _fail(exc)


HANDLERS = {
    "artifact_publish": handle_publish,
    "artifact_update": handle_update,
    "artifact_list": handle_list,
    "artifact_delete": handle_delete,
    "artifact_share": handle_share,
    "artifact_revoke_share": handle_revoke_share,
    "artifact_data": handle_data,
}


def check_available() -> bool:
    return configured()


def register_tools(ctx) -> None:
    for schema, name in TOOLS:
        ctx.register_tool(
            name=name,
            toolset=TOOLSET,
            schema=schema,
            handler=HANDLERS[name],
            check_fn=check_available,
            emoji=EMOJI,
        )
