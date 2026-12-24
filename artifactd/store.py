"""Metadata store: artifacts, versions, share links, visitors, audit events."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from typing import Any

from .auth import hash_secret, new_id, new_share_token, new_visitor_secret
from .db import connect
from .errors import ApiError

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
RESERVED_SLUGS = {"admin", "api", "sdk", "s", "a", "static", "health", "favicon.ico", "robots.txt"}
STATUSES = {"published", "unpublished"}


def now_ms() -> int:
    return int(time.time() * 1000)


def slugify(title: str) -> str:
    s = title.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return (s or "artifact")[:48].rstrip("-") or "artifact"


class Store:
    def __init__(self, config):
        self.cfg = config
        self.db_path = config.db_path
        self.contents_dir = config.contents_dir

    # ---- content-addressed HTML storage --------------------------------
    def _write_content(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        target = self.contents_dir / f"{sha}.html"
        if not target.exists():
            tmp = self.contents_dir / f".{sha}.{secrets.token_hex(4)}.tmp"
            tmp.write_bytes(data)
            tmp.replace(target)
        return sha

    def _read_content(self, sha: str) -> bytes:
        return (self.contents_dir / f"{sha}.html").read_bytes()

    def _validate_html(self, html: bytes, note: str = "") -> bytes:
        if not isinstance(html, (bytes, bytearray)) or len(html) == 0:
            raise ApiError("invalid", "html content is required")
        if len(html) > self.cfg.max_artifact_bytes:
            raise ApiError(
                "payload_too_large",
                f"html is larger than the {self.cfg.max_artifact_bytes} byte limit",
            )
        try:
            bytes(html).decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError("invalid", "html must be UTF-8 text") from None
        return bytes(html)

    # ---- audit ---------------------------------------------------------
    @staticmethod
    def _event(
        conn: sqlite3.Connection,
        artifact_id: str | None,
        kind: str,
        actor: str,
        detail: dict[str, Any] | None = None,
        visitor_id: str | None = None,
        share_id: str | None = None,
        ip_hash: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO events (ts, artifact_id, kind, actor, visitor_id, share_id, ip_hash, detail) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                now_ms(),
                artifact_id,
                kind,
                actor,
                visitor_id,
                share_id,
                ip_hash,
                json.dumps(detail, separators=(",", ":")) if detail else None,
            ),
        )

    def record_event(self, artifact_id, kind, actor, detail=None, visitor_id=None, share_id=None, ip_hash=None):
        with connect(self.db_path) as conn:
            self._event(conn, artifact_id, kind, actor, detail, visitor_id, share_id, ip_hash)

    def list_events(
        self,
        artifact_id: str | None = None,
        kind: str | None = None,
        actor: str | None = None,
        since: int | None = None,
        until: int | None = None,
        limit: int = 100,
        cursor: int | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        where: list[str] = []
        args: list[Any] = []
        if artifact_id:
            where.append("artifact_id = ?")
            args.append(artifact_id)
        if kind:
            where.append("kind = ?")
            args.append(kind)
        if actor:
            where.append("actor = ?")
            args.append(actor)
        if since is not None:
            where.append("ts >= ?")
            args.append(int(since))
        if until is not None:
            where.append("ts <= ?")
            args.append(int(until))
        if cursor is not None:
            where.append("id < ?")
            args.append(int(cursor))
        sql = "SELECT * FROM events"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit + 1)
        with connect(self.db_path) as conn:
            rows = [dict(r) for r in conn.execute(sql, args).fetchall()]
        more = len(rows) > limit
        rows = rows[:limit]
        items = []
        for r in rows:
            items.append(
                {
                    "id": r["id"],
                    "ts": r["ts"],
                    "artifact_id": r["artifact_id"],
                    "kind": r["kind"],
                    "actor": r["actor"],
                    "visitor_id": r["visitor_id"],
                    "share_id": r["share_id"],
                    "detail": json.loads(r["detail"]) if r["detail"] else None,
                }
            )
        return {"items": items, "next": str(rows[-1]["id"]) if more and rows else None}

    # ---- artifacts -----------------------------------------------------
    def _row_artifact(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "slug": row["slug"],
            "title": row["title"],
            "description": row["description"],
            "status": row["status"],
            "current_version": row["current_version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "url": f"{self.cfg.public_origin}/a/{row['slug']}/",
        }

    def _unique_slug(self, conn: sqlite3.Connection, base: str, exclude_id: str | None = None) -> str:
        base = base or "artifact"
        candidate = base
        n = 2
        while True:
            if candidate not in RESERVED_SLUGS:
                row = conn.execute("SELECT id FROM artifacts WHERE slug = ?", (candidate,)).fetchone()
                if row is None or row["id"] == exclude_id:
                    return candidate
            candidate = f"{base}-{n}"
            n += 1

    def create_artifact(
        self,
        title: str,
        html: bytes,
        slug: str | None = None,
        description: str = "",
        note: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(title, str) or not title.strip():
            raise ApiError("invalid", "title is required")
        if len(title) > 200:
            raise ApiError("invalid", "title is too long (max 200 chars)")
        if not isinstance(description, str) or len(description) > 2000:
            raise ApiError("invalid", "description must be a string (max 2000 chars)")
        html = self._validate_html(html)
        if slug is not None:
            if not isinstance(slug, str) or not SLUG_RE.match(slug) or slug in RESERVED_SLUGS:
                raise ApiError("invalid", "slug must match [a-z0-9][a-z0-9-]{0,63} and not be reserved")
        sha = self._write_content(html)
        ts = now_ms()
        art_id = new_id("art", 8)
        with connect(self.db_path) as conn:
            final_slug = slug or self._unique_slug(conn, slugify(title))
            if slug:
                clash = conn.execute("SELECT id FROM artifacts WHERE slug = ?", (slug,)).fetchone()
                if clash is not None:
                    raise ApiError("conflict", f"slug '{slug}' is already in use")
            conn.execute(
                "INSERT INTO artifacts (id, slug, title, description, status, current_version, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (art_id, final_slug, title.strip(), description, "published", 1, ts, ts),
            )
            conn.execute(
                "INSERT INTO versions (artifact_id, version, sha256, bytes, note, created_at) VALUES (?,?,?,?,?,?)",
                (art_id, 1, sha, len(html), note, ts),
            )
            self._event(conn, art_id, "artifact.create", "owner", {"slug": final_slug, "version": 1, "bytes": len(html)})
            row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (art_id,)).fetchone()
        return self._row_artifact(row)

    @staticmethod
    def _norm_art_ref(ref: str) -> str:
        return ref

    def get_artifact(self, id_or_slug: str) -> dict[str, Any]:
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? OR slug = ?", (id_or_slug, id_or_slug)
            ).fetchone()
            if row is None:
                raise ApiError("not_found", "artifact not found")
            return self._row_artifact(row)

    def get_artifact_full(self, id_or_slug: str, doc_counts: int | None = None) -> dict[str, Any]:
        art = self.get_artifact(id_or_slug)
        with connect(self.db_path) as conn:
            versions = [
                {
                    "version": r["version"],
                    "bytes": r["bytes"],
                    "note": r["note"],
                    "created_at": r["created_at"],
                    "sha256": r["sha256"],
                }
                for r in conn.execute(
                    "SELECT * FROM versions WHERE artifact_id = ? ORDER BY version DESC", (art["id"],)
                ).fetchall()
            ]
            n_shares = conn.execute("SELECT COUNT(*) c FROM shares WHERE artifact_id = ?", (art["id"],)).fetchone()["c"]
            n_visitors = conn.execute(
                "SELECT COUNT(*) c FROM visitors WHERE artifact_id = ?", (art["id"],)
            ).fetchone()["c"]
        art = dict(art)
        art["versions"] = versions
        art["usage"] = {"versions": len(versions), "shares": n_shares, "visitors": n_visitors, "docs": doc_counts}
        return art

    def list_artifacts(self) -> list[dict[str, Any]]:
        with connect(self.db_path) as conn:
            rows = conn.execute("SELECT * FROM artifacts ORDER BY updated_at DESC").fetchall()
            out = []
            for r in rows:
                a = self._row_artifact(r)
                a["shares"] = conn.execute(
                    "SELECT COUNT(*) c FROM shares WHERE artifact_id = ? AND revoked_at IS NULL", (r["id"],)
                ).fetchone()["c"]
                a["visitors"] = conn.execute(
                    "SELECT COUNT(*) c FROM visitors WHERE artifact_id = ?", (r["id"],)
                ).fetchone()["c"]
                out.append(a)
        return out

    def update_artifact(self, id_or_slug: str, fields: dict[str, Any]) -> dict[str, Any]:
        art = self.get_artifact(id_or_slug)
        allowed = {"title", "description", "slug", "status"}
        unknown = set(fields) - allowed
        if unknown:
            raise ApiError("invalid", f"unknown fields: {', '.join(sorted(unknown))}")
        changed: list[str] = []
        updates: dict[str, Any] = {}
        if "title" in fields:
            t = fields["title"]
            if not isinstance(t, str) or not t.strip() or len(t) > 200:
                raise ApiError("invalid", "invalid title")
            updates["title"] = t.strip()
            changed.append("title")
        if "description" in fields:
            d = fields["description"]
            if not isinstance(d, str) or len(d) > 2000:
                raise ApiError("invalid", "invalid description")
            updates["description"] = d
            changed.append("description")
        if "status" in fields:
            st = fields["status"]
            if st not in STATUSES:
                raise ApiError("invalid", "status must be published or unpublished")
            updates["status"] = st
            changed.append("status")
        if "slug" in fields:
            sl = fields["slug"]
            if not isinstance(sl, str) or not SLUG_RE.match(sl) or sl in RESERVED_SLUGS:
                raise ApiError("invalid", "invalid slug")
            updates["slug"] = sl
            changed.append("slug")
        if not updates:
            return art
        ts = now_ms()
        updates["updated_at"] = ts
        with connect(self.db_path) as conn:
            if "slug" in updates:
                clash = conn.execute(
                    "SELECT id FROM artifacts WHERE slug = ? AND id != ?", (updates["slug"], art["id"])
                ).fetchone()
                if clash is not None:
                    raise ApiError("conflict", f"slug '{updates['slug']}' is already in use")
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE artifacts SET {sets} WHERE id = ?", (*updates.values(), art["id"]))
            kind = "artifact.update"
            if updates.get("status") == "unpublished" and art["status"] != "unpublished":
                kind = "artifact.unpublish"
            self._event(conn, art["id"], kind, "owner", {"fields": changed})
        return self.get_artifact(art["id"])

    def publish_version(self, id_or_slug: str, html: bytes, note: str | None = None) -> dict[str, Any]:
        art = self.get_artifact(id_or_slug)
        html = self._validate_html(html)
        sha = self._write_content(html)
        ts = now_ms()
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) v FROM versions WHERE artifact_id = ?", (art["id"],)
            ).fetchone()
            version = int(row["v"]) + 1
            conn.execute(
                "INSERT INTO versions (artifact_id, version, sha256, bytes, note, created_at) VALUES (?,?,?,?,?,?)",
                (art["id"], version, sha, len(html), note, ts),
            )
            conn.execute(
                "UPDATE artifacts SET current_version = ?, status = 'published', updated_at = ? WHERE id = ?",
                (version, ts, art["id"]),
            )
            self._event(conn, art["id"], "artifact.publish_version", "owner", {"version": version, "bytes": len(html), "note": note})
        out = self.get_artifact(art["id"])
        out["version"] = version
        return out

    def current_html(self, art_or_slug: str) -> tuple[dict[str, Any], int, bytes]:
        art = self.get_artifact(art_or_slug)
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT version, sha256 FROM versions WHERE artifact_id = ? AND version = ?",
                (art["id"], art["current_version"]),
            ).fetchone()
            if row is None:
                raise ApiError("not_found", "artifact has no current version")
        return art, int(row["version"]), self._read_content(row["sha256"])

    def delete_artifact(self, id_or_slug: str, docs_deleted: int = 0) -> dict[str, Any]:
        art = self.get_artifact(id_or_slug)
        with connect(self.db_path) as conn:
            versions = [
                dict(r)
                for r in conn.execute("SELECT * FROM versions WHERE artifact_id = ?", (art["id"],)).fetchall()
            ]
            conn.execute("DELETE FROM versions WHERE artifact_id = ?", (art["id"],))
            conn.execute("DELETE FROM shares WHERE artifact_id = ?", (art["id"],))
            conn.execute("DELETE FROM visitors WHERE artifact_id = ?", (art["id"],))
            conn.execute("DELETE FROM artifacts WHERE id = ?", (art["id"],))
            self._event(conn, art["id"], "artifact.delete", "owner", {"versions_deleted": len(versions), "docs_deleted": docs_deleted})
            # remove content files no longer referenced by any version
            for v in versions:
                ref = conn.execute("SELECT 1 FROM versions WHERE sha256 = ? LIMIT 1", (v["sha256"],)).fetchone()
                if ref is None:
                    try:
                        (self.contents_dir / f"{v['sha256']}.html").unlink()
                    except FileNotFoundError:
                        pass
        return {"deleted": True, "versions_deleted": len(versions), "docs_deleted": docs_deleted}

    # ---- share links ---------------------------------------------------
    def _row_share(self, r: sqlite3.Row, visitors: int | None = None) -> dict[str, Any]:
        d = {
            "id": r["id"],
            "artifact_id": r["artifact_id"],
            "label": r["label"],
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "revoked_at": r["revoked_at"],
            "last_used_at": r["last_used_at"],
            "uses": r["uses"],
        }
        if visitors is not None:
            d["visitors"] = visitors
        return d

    def create_share(self, id_or_slug: str, expires_in_seconds: int | None = None, label: str | None = None) -> dict[str, Any]:
        art = self.get_artifact(id_or_slug)
        if expires_in_seconds is not None:
            if isinstance(expires_in_seconds, bool) or not isinstance(expires_in_seconds, int):
                raise ApiError("invalid", "expires_in_seconds must be an integer or null")
            if expires_in_seconds < 60 or expires_in_seconds > 10 * 365 * 24 * 3600:
                raise ApiError("invalid", "expires_in_seconds must be between 60 and 10 years")
        if label is not None and (not isinstance(label, str) or len(label) > 100):
            raise ApiError("invalid", "label must be a string (max 100 chars)")
        token = new_share_token()
        ts = now_ms()
        share_id = new_id("shr", 8)
        expires_at = ts + expires_in_seconds * 1000 if expires_in_seconds else None
        with connect(self.db_path) as conn:
            n = conn.execute(
                "SELECT COUNT(*) c FROM shares WHERE artifact_id = ? AND revoked_at IS NULL", (art["id"],)
            ).fetchone()["c"]
            if n >= self.cfg.max_shares_per_artifact:
                raise ApiError("quota_exceeded", f"share link limit reached ({self.cfg.max_shares_per_artifact})")
            conn.execute(
                "INSERT INTO shares (id, artifact_id, token_hash, label, created_at, expires_at) VALUES (?,?,?,?,?,?)",
                (share_id, art["id"], hash_secret(token), label, ts, expires_at),
            )
            self._event(conn, art["id"], "share.create", "owner", {"share_id": share_id, "expires_at": expires_at, "label": label}, share_id=share_id)
        return {
            "id": share_id,
            "url": f"{self.cfg.public_origin}/s/{token}",
            "token": token,
            "expires_at": expires_at,
            "label": label,
            "created_at": ts,
        }

    def list_shares(self, id_or_slug: str) -> list[dict[str, Any]]:
        art = self.get_artifact(id_or_slug)
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT s.*, (SELECT COUNT(*) FROM visitors v WHERE v.share_id = s.id) AS visitors "
                "FROM shares s WHERE s.artifact_id = ? ORDER BY s.created_at DESC",
                (art["id"],),
            ).fetchall()
        return [self._row_share(r, visitors=r["visitors"]) for r in rows]

    def get_share_by_token(self, token: str) -> sqlite3.Row | None:
        with connect(self.db_path) as conn:
            return conn.execute("SELECT * FROM shares WHERE token_hash = ?", (hash_secret(token),)).fetchone()

    def revoke_share(self, share_id: str) -> dict[str, Any]:
        ts = now_ms()
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM shares WHERE id = ?", (share_id,)).fetchone()
            if row is None:
                raise ApiError("not_found", "share link not found")
            if row["revoked_at"] is None:
                conn.execute("UPDATE shares SET revoked_at = ? WHERE id = ?", (ts, share_id))
                cur = conn.execute(
                    "UPDATE visitors SET revoked_at = ? WHERE share_id = ? AND revoked_at IS NULL", (ts, share_id)
                )
                self._event(
                    conn, row["artifact_id"], "share.revoke", "owner",
                    {"share_id": share_id, "visitors_revoked": cur.rowcount},
                    share_id=share_id,
                )
            out = self._row_share(conn.execute("SELECT * FROM shares WHERE id = ?", (share_id,)).fetchone())
        return out

    # ---- visitors ------------------------------------------------------
    def _row_visitor(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "artifact_id": r["artifact_id"],
            "share_id": r["share_id"],
            "created_at": r["created_at"],
            "last_seen_at": r["last_seen_at"],
            "expires_at": r["expires_at"],
            "revoked_at": r["revoked_at"],
        }

    def redeem_share(self, token: str, ip_hash: str | None = None, user_agent: str | None = None) -> dict[str, Any]:
        """Redeem a share token: mint a visitor + personal secret. Raises ApiError when unusable."""
        ts = now_ms()
        secret = new_visitor_secret()
        visitor_id = new_id("vis", 8)
        with connect(self.db_path) as conn:
            share = conn.execute("SELECT * FROM shares WHERE token_hash = ?", (hash_secret(token),)).fetchone()
            if share is None or share["revoked_at"] is not None:
                self._event(conn, share["artifact_id"] if share else None, "auth.denied", "anon", {"path": "/s/", "reason": "bad_or_revoked_link"}, ip_hash=ip_hash)
                raise ApiError("not_found", "this link is not valid")
            if share["expires_at"] is not None and share["expires_at"] <= ts:
                self._event(conn, share["artifact_id"], "auth.denied", "anon", {"path": "/s/", "reason": "expired_link"}, share_id=share["id"], ip_hash=ip_hash)
                raise ApiError("not_found", "this link has expired")
            art = conn.execute("SELECT * FROM artifacts WHERE id = ?", (share["artifact_id"],)).fetchone()
            if art is None:
                raise ApiError("not_found", "this link is not valid")
            n = conn.execute("SELECT COUNT(*) c FROM visitors WHERE artifact_id = ?", (art["id"],)).fetchone()["c"]
            if n >= self.cfg.max_visitors_per_artifact:
                raise ApiError("quota_exceeded", "too many visitors for this artifact")
            expires_at = share["expires_at"]
            conn.execute(
                "INSERT INTO visitors (id, artifact_id, share_id, secret_hash, created_at, expires_at, user_agent) VALUES (?,?,?,?,?,?,?)",
                (visitor_id, art["id"], share["id"], hash_secret(secret), ts, expires_at, (user_agent or "")[:200] or None),
            )
            conn.execute(
                "UPDATE shares SET uses = uses + 1, last_used_at = ? WHERE id = ?", (ts, share["id"])
            )
            self._event(conn, art["id"], "share.redeem", "visitor", {"share_id": share["id"], "visitor_id": visitor_id}, visitor_id=visitor_id, share_id=share["id"], ip_hash=ip_hash)
            self._event(conn, art["id"], "visitor.create", "system", {"visitor_id": visitor_id, "share_id": share["id"]}, visitor_id=visitor_id, share_id=share["id"])
            out = {
                "visitor_id": visitor_id,
                "artifact_id": art["id"],
                "slug": art["slug"],
                "title": art["title"],
                "share_id": share["id"],
                "expires_at": expires_at,
            }
        out["secret"] = secret
        return out

    def resolve_visitor(self, artifact_id: str, secret: str) -> dict[str, Any] | None:
        """Find an active visitor by personal secret for this artifact."""
        ts = now_ms()
        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM visitors WHERE secret_hash = ? AND artifact_id = ?", (hash_secret(secret), artifact_id)
            ).fetchone()
            if row is None or row["revoked_at"] is not None:
                return None
            if row["expires_at"] is not None and row["expires_at"] <= ts:
                return None
            share = conn.execute("SELECT * FROM shares WHERE id = ?", (row["share_id"],)).fetchone()
            if share is None or share["revoked_at"] is not None:
                return None
            conn.execute("UPDATE visitors SET last_seen_at = ? WHERE id = ?", (ts, row["id"]))
            return self._row_visitor(row)

    def visitor_by_id(self, visitor_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
        return self._row_visitor(row) if row else None

    def visitor_secret_ok(self, visitor_id: str, artifact_id: str) -> bool:
        """Whether a visitor identity still exists, is active, and its link is live."""
        ts = now_ms()
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
            if row is None or row["artifact_id"] != artifact_id or row["revoked_at"] is not None:
                return False
            if row["expires_at"] is not None and row["expires_at"] <= ts:
                return False
            share = conn.execute("SELECT revoked_at FROM shares WHERE id = ?", (row["share_id"],)).fetchone()
            return share is not None and share["revoked_at"] is None

    def list_visitors(self, id_or_slug: str) -> list[dict[str, Any]]:
        art = self.get_artifact(id_or_slug)
        with connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM visitors WHERE artifact_id = ? ORDER BY created_at DESC", (art["id"],)
            ).fetchall()
        return [self._row_visitor(r) for r in rows]

    def revoke_visitor(self, visitor_id: str, actor: str = "owner") -> dict[str, Any]:
        ts = now_ms()
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
            if row is None:
                raise ApiError("not_found", "visitor not found")
            if row["revoked_at"] is None:
                conn.execute("UPDATE visitors SET revoked_at = ? WHERE id = ?", (ts, visitor_id))
                self._event(conn, row["artifact_id"], "visitor.revoke", actor, {"visitor_id": visitor_id}, visitor_id=visitor_id)
            out = self._row_visitor(conn.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone())
        return out

    def touch_visitor(self, visitor_id: str) -> None:
        with connect(self.db_path) as conn:
            conn.execute("UPDATE visitors SET last_seen_at = ? WHERE id = ?", (now_ms(), visitor_id))

    def counts(self, id_or_slug: str) -> dict[str, int]:
        art = self.get_artifact(id_or_slug)
        with connect(self.db_path) as conn:
            shares = conn.execute(
                "SELECT COUNT(*) c FROM shares WHERE artifact_id = ? AND revoked_at IS NULL", (art["id"],)
            ).fetchone()["c"]
            visitors = conn.execute(
                "SELECT COUNT(*) c FROM visitors WHERE artifact_id = ?", (art["id"],)
            ).fetchone()["c"]
        return {"shares": shares, "visitors": visitors}

    # ---- owner sign-in codes (one-time, short-lived) -------------------
    def create_owner_code(self, id_or_slug: str, ttl_seconds: int = 120) -> dict[str, Any]:
        """Mint a single-use owner sign-in code (exchanged at /o/<code> for an owner cookie)."""
        art = self.get_artifact(id_or_slug)
        code = secrets.token_urlsafe(32)
        ts = now_ms()
        expires_at = ts + int(ttl_seconds) * 1000
        with connect(self.db_path) as conn:
            conn.execute(
                "DELETE FROM owner_codes WHERE expires_at < ? OR used_at IS NOT NULL", (ts - 24 * 3600 * 1000,)
            )
            conn.execute(
                "INSERT INTO owner_codes (code_hash, artifact_id, created_at, expires_at) VALUES (?,?,?,?)",
                (hash_secret(code), art["id"], ts, expires_at),
            )
        return {
            "code": code,
            "artifact_id": art["id"],
            "slug": art["slug"],
            "url": f"{self.cfg.public_origin}/o/{code}",
            "expires_in": int(ttl_seconds),
        }

    def consume_owner_code(self, code: str) -> dict[str, Any] | None:
        """Exchange an owner sign-in code for the artifact (or None when invalid/used/expired)."""
        ts = now_ms()
        h = hash_secret(code)
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM owner_codes WHERE code_hash = ?", (h,)).fetchone()
            if row is None or row["used_at"] is not None or row["expires_at"] <= ts:
                return None
            art = conn.execute("SELECT * FROM artifacts WHERE id = ?", (row["artifact_id"],)).fetchone()
            if art is None:
                return None
            conn.execute("UPDATE owner_codes SET used_at = ? WHERE code_hash = ?", (ts, h))
            self._event(conn, art["id"], "owner.signin", "owner", {"slug": art["slug"]})
            return self._row_artifact(art)

    # ---- personal link lookup ------------------------------------------
    def resolve_visitor_token(self, secret: str) -> dict[str, Any] | None:
        """Resolve a personal-link token to (visitor, artifact) when active, else None."""
        ts = now_ms()
        with connect(self.db_path) as conn:
            row = conn.execute("SELECT * FROM visitors WHERE secret_hash = ?", (hash_secret(secret),)).fetchone()
            if row is None or row["revoked_at"] is not None:
                return None
            if row["expires_at"] is not None and row["expires_at"] <= ts:
                return None
            share = conn.execute("SELECT revoked_at FROM shares WHERE id = ?", (row["share_id"],)).fetchone()
            if share is None or share["revoked_at"] is not None:
                return None
            art = conn.execute("SELECT * FROM artifacts WHERE id = ?", (row["artifact_id"],)).fetchone()
            if art is None:
                return None
            conn.execute("UPDATE visitors SET last_seen_at = ? WHERE id = ?", (ts, row["id"]))
            return {"visitor": self._row_visitor(row), "artifact": self._row_artifact(art)}

    def purge_events(self) -> int:
        with connect(self.db_path) as conn:
            cur = conn.execute("DELETE FROM events")
            return cur.rowcount
