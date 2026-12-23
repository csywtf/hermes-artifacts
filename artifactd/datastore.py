"""MontyDB-backed document store for artifacts.

One MontyDB database per artifact. Two logical stores share it via collection
name prefixes:
  common ("db"  in the SDK) -> collection "c_<name>"
  user   ("myDb" in the SDK) -> collection "u_<name>", every doc stamped
                               with `_visitor` (never trusted from the client)

Document layout: for object bodies the body fields live at the document's top
level (so filters look like `{"status": "open"}`); non-object bodies live under
`_value`. Reserved keys start with "_" and clients may not set them (except
`_expires_at` for TTL).
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Iterator

from montydb import MontyClient

from .filters import FilterError, validate_filter

COLLECTION_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,49}$")
DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RESERVED_INTERNAL = {"_id", "_rev", "_visitor", "_created_at", "_updated_at", "_value"}
PREFIX = {"common": "c_", "user": "u_"}


class DataError(ValueError):
    """Invalid collection name, doc id, or body."""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json_size(value: Any) -> int:
    try:
        return len(json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise DataError(f"body is not valid JSON: {exc}") from None


def check_collection(name: Any) -> str:
    if not isinstance(name, str) or not COLLECTION_RE.match(name):
        raise DataError("collection name must match [A-Za-z][A-Za-z0-9_-]{0,49}")
    return name


def check_doc_id(doc_id: Any) -> str:
    if not isinstance(doc_id, str) or not DOC_ID_RE.match(doc_id):
        raise DataError("doc id must match [A-Za-z0-9][A-Za-z0-9._-]{0,63}")
    return doc_id


def _check_body(body: Any, max_bytes: int) -> None:
    if _json_size(body) > max_bytes:
        raise DataError(f"document body larger than {max_bytes} bytes")
    if isinstance(body, dict):
        for key in body:
            if not isinstance(key, str):
                raise DataError("body keys must be strings")
            if key in RESERVED_INTERNAL:
                raise DataError(f"body key {key!r} is reserved")
            if key.startswith("_") and key != "_expires_at":
                raise DataError("body keys starting with '_' are reserved (only _expires_at is allowed)")
        exp = body.get("_expires_at")
        if exp is not None and (isinstance(exp, bool) or not isinstance(exp, int) or exp < 0):
            raise DataError("_expires_at must be a unix-ms integer")


def public_doc_id(physical_id: str) -> str:
    """Internal ids for user-scope docs are `<doc_id>@<visitor_id>`; expose only the doc id."""
    return physical_id.split("@", 1)[0]


def _public(doc: dict[str, Any], include: str | None = None) -> dict[str, Any]:
    doc_id = public_doc_id(doc["_id"])
    if "_value" in doc:
        body = doc["_value"]
    else:
        body = {k: v for k, v in doc.items() if not k.startswith("_")}
    if include == "meta":
        return {"id": doc_id, "rev": doc.get("_rev", 1), "updated_at": doc.get("_updated_at")}
    if include == "body":
        return {"id": doc_id, "body": body}
    return {"id": doc_id, "body": body, "rev": doc.get("_rev", 1), "updated_at": doc.get("_updated_at")}


def _encode(body: Any, doc_id: str, rev: int, created: int, updated: int, visitor: str | None) -> dict[str, Any]:
    if isinstance(body, dict):
        doc = dict(body)
        doc.update({"_id": doc_id, "_rev": rev, "_created_at": created, "_updated_at": updated})
    else:
        doc = {"_value": body, "_id": doc_id, "_rev": rev, "_created_at": created, "_updated_at": updated}
    if visitor is not None:
        doc["_visitor"] = visitor
    return doc


class MontyStore:
    def __init__(self, repo_dir, config):
        self._repo_dir = str(repo_dir)
        self.cfg = config
        self._client = MontyClient(self._repo_dir, storage="sqlite")
        self._lock = threading.RLock()

    # ---- helpers -------------------------------------------------------
    def _db(self, artifact_id: str):
        return self._client[f"a_{artifact_id}"]

    def _col(self, artifact_id: str, scope: str, collection: str):
        return self._db(artifact_id)[PREFIX[scope] + collection]

    def _active(self, now: int) -> dict[str, Any]:
        return {"$or": [{ "_expires_at": {"$exists": False}}, {"_expires_at": {"$gt": now}}]}

    def _scoped_filter(self, base: dict[str, Any], visitor: str | None, now: int) -> dict[str, Any]:
        clauses: list[dict[str, Any]] = [self._active(now)]
        if base:
            clauses.append(base)
        if visitor is not None:
            clauses.append({"_visitor": visitor})
        return {"$and": clauses}

    @staticmethod
    def _phys_id(scope: str, doc_id: str, visitor_id: str | None) -> str:
        """Physical `_id` in the collection: `<doc_id>` for common, `<doc_id>@<visitor>` for user."""
        if scope == "user":
            if visitor_id is None:
                raise DataError("visitor_id is required for user scope writes")
            return f"{doc_id}@{visitor_id}"
        return doc_id

    def _find_existing(self, col, scope: str, doc_id: str, visitor_id: str | None):
        """Find an existing doc for (scope, doc_id[, visitor]); owner reads may omit visitor."""
        if scope == "common":
            return col.find_one({"_id": doc_id})
        if visitor_id is not None:
            return col.find_one({"_id": f"{doc_id}@{visitor_id}", "_visitor": visitor_id})
        return col.find_one(
            {"_id": {"$gte": f"{doc_id}@", "$lt": f"{doc_id}@\uffff"}, "_visitor": {"$exists": True}}
        )

    # ---- collections ---------------------------------------------------
    def list_collections(self, artifact_id: str) -> dict[str, list[dict[str, Any]]]:
        db = self._db(artifact_id)
        out: dict[str, list[dict[str, Any]]] = {"common": [], "user": []}
        with self._lock:
            try:
                names = list(db.list_collection_names())
            except Exception:
                names = []
            for physical in sorted(names):
                for scope, pref in PREFIX.items():
                    if physical.startswith(pref):
                        col = db[physical]
                        out[scope].append(
                            {
                                "name": physical[len(pref):],
                                "docs": col.count_documents({}),
                            }
                        )
        return out

    def collection_stats(self, artifact_id: str) -> dict[str, Any]:
        data = self.list_collections(artifact_id)
        total = 0
        bytes_ = 0
        with self._lock:
            db = self._db(artifact_id)
            for scope, pref in PREFIX.items():
                for entry in data[scope]:
                    col = db[pref + entry["name"]]
                    for doc in col.find({}):
                        total += 1
                        try:
                            bytes_ += _json_size(doc)
                        except DataError:
                            pass
                    entry["bytes"] = bytes_
        return {"collections": data, "docs": total, "bytes": bytes_}

    # ---- reads ---------------------------------------------------------
    def find(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        filter_obj: Any = None,
        sort: Any = None,
        limit: int = 50,
        skip: int = 0,
        include: str | None = None,
        visitor_id: str | None = None,
    ) -> dict[str, Any]:
        """Run a validated find. `visitor_id` is required (auto-filter) for user scope."""
        if scope not in PREFIX:
            raise DataError("scope must be common or user")
        col = self._col(artifact_id, scope, check_collection(collection))
        try:
            base = validate_filter(filter_obj)
        except FilterError as exc:
            raise DataError(str(exc)) from None
        now = _now_ms()
        flt = self._scoped_filter(base, visitor_id if scope == "user" else None, now)
        sort_pairs = self._parse_sort(sort)
        with self._lock:
            cursor = col.find(flt)
            if sort_pairs:
                cursor = cursor.sort(sort_pairs)
            else:
                cursor = cursor.sort([("_id", 1)])
            if skip:
                cursor = cursor.skip(skip)
            if limit:
                cursor = cursor.limit(limit)
            docs = list(cursor)
        items = [_public(d, include) for d in docs if not self._is_expired(d, now)]
        nxt = None
        if limit and len(docs) == limit and docs:
            last_id = docs[-1]["_id"]
            if not sort_pairs or sort_pairs == [("_id", 1)]:
                nxt = last_id
        return {"items": items, "next": nxt}

    @staticmethod
    def _parse_sort(sort: Any) -> list[tuple[str, int]]:
        if not sort:
            return []
        if isinstance(sort, dict):
            pairs = list(sort.items())
        elif isinstance(sort, list):
            pairs = []
            for item in sort:
                if not isinstance(item, dict) or len(item) != 1:
                    raise DataError("sort must be {field: 1|-1} entries")
                pairs.extend(item.items())
        else:
            raise DataError("sort must be an array of {field: 1|-1}")
        out = []
        for field, direction in pairs:
            if not isinstance(field, str) or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,3}$", field):
                raise DataError("bad sort field")
            if direction not in (1, -1):
                raise DataError("sort direction must be 1 or -1")
            out.append((field, int(direction)))
        if len(out) > 5:
            raise DataError("sort accepts at most 5 keys")
        return out

    @staticmethod
    def _is_expired(doc: dict[str, Any], now: int) -> bool:
        exp = doc.get("_expires_at")
        return isinstance(exp, (int, float)) and exp <= now

    def count(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        filter_obj: Any = None,
        visitor_id: str | None = None,
    ) -> int:
        col = self._col(artifact_id, scope, check_collection(collection))
        try:
            base = validate_filter(filter_obj)
        except FilterError as exc:
            raise DataError(str(exc)) from None
        now = _now_ms()
        flt = self._scoped_filter(base, visitor_id if scope == "user" else None, now)
        with self._lock:
            return int(col.count_documents(flt))

    def get(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        doc_id: str,
        visitor_id: str | None = None,
    ) -> dict[str, Any] | None:
        col = self._col(artifact_id, scope, check_collection(collection))
        doc_id = check_doc_id(doc_id)
        with self._lock:
            doc = self._find_existing(col, scope, doc_id, visitor_id)
        if not doc:
            return None
        if self._is_expired(doc, _now_ms()):
            return None
        return _public(doc)

    def list_docs(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        prefix: str = "",
        limit: int = 50,
        cursor: str | None = None,
        include: str | None = None,
        visitor_id: str | None = None,
    ) -> dict[str, Any]:
        col = self._col(artifact_id, scope, check_collection(collection))
        if not isinstance(prefix, str) or not re.match(r"^[A-Za-z0-9._-]{0,64}$", prefix):
            raise DataError("bad prefix")
        now = _now_ms()
        clauses: list[dict[str, Any]] = [self._active(now)]
        if prefix:
            clauses.append({"_id": {"$gte": prefix, "$lt": prefix + "\uffff"}})
        if cursor:
            clauses.append({"_id": {"$gt": cursor}})
        if scope == "user" and visitor_id is not None:
            clauses.append({"_visitor": visitor_id})
        flt = {"$and": clauses}
        with self._lock:
            docs = list(col.find(flt).sort([("_id", 1)]).limit(limit + 1))
        more = len(docs) > limit
        docs = docs[:limit]
        docs = [d for d in docs if not self._is_expired(d, now)]
        items = [_public(d, include) for d in docs]
        nxt = docs[-1]["_id"] if more and docs else None
        return {"items": items, "next": nxt}

    # ---- writes --------------------------------------------------------
    def put(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        doc_id: str,
        body: Any,
        visitor_id: str | None = None,
        expected_rev: int | None = None,
    ) -> dict[str, Any]:
        if scope not in PREFIX:
            raise DataError("scope must be common or user")
        if scope == "user" and visitor_id is None:
            raise DataError("visitor_id is required for user scope")
        col = self._col(artifact_id, scope, check_collection(collection))
        doc_id = check_doc_id(doc_id)
        if body is None:
            return self.delete(artifact_id, scope, collection, doc_id, visitor_id=visitor_id)
        _check_body(body, self.cfg.max_doc_bytes)
        now = _now_ms()
        phys = self._phys_id(scope, doc_id, visitor_id)
        with self._lock:
            existing = col.find_one({"_id": phys})
            if existing is not None and self._is_expired(existing, now):
                col.delete_one({"_id": phys})
                existing = None
            if existing is None:
                current = col.count_documents({"_visitor": visitor_id} if scope == "user" else {})
                if current >= self.cfg.max_docs_per_artifact:
                    raise QuotaError(f"document limit reached ({self.cfg.max_docs_per_artifact})")
                doc = _encode(body, phys, 1, now, now, visitor_id if scope == "user" else None)
                col.insert_one(doc)
                rev = 1
            else:
                if expected_rev is not None and existing.get("_rev") != expected_rev:
                    raise ConflictError(int(existing.get("_rev", 1)))
                rev = int(existing.get("_rev", 1)) + 1
                created = int(existing.get("_created_at", now))
                doc = _encode(body, phys, rev, created, now, visitor_id if scope == "user" else None)
                col.replace_one({"_id": phys}, doc)
        return {"id": doc_id, "rev": rev, "updated_at": now}

    def patch(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        doc_id: str,
        fields: dict[str, Any],
        visitor_id: str | None = None,
        expected_rev: int | None = None,
    ) -> dict[str, Any]:
        if not isinstance(fields, dict) or not fields:
            raise DataError("patch body must be a non-empty object")
        if scope == "user" and visitor_id is None:
            raise DataError("visitor_id is required for user scope")
        col = self._col(artifact_id, scope, check_collection(collection))
        doc_id = check_doc_id(doc_id)
        now = _now_ms()
        with self._lock:
            existing = self._find_existing(col, scope, doc_id, visitor_id)
            if existing is None or self._is_expired(existing, now):
                raise KeyError(doc_id)
            if expected_rev is not None and existing.get("_rev") != expected_rev:
                raise ConflictError(int(existing.get("_rev", 1)))
            if "_value" in existing:
                raise DataError("cannot patch a non-object document")
            body = {k: v for k, v in existing.items() if not k.startswith("_")}
            body.update(fields)
            _check_body(body, self.cfg.max_doc_bytes)
            rev = int(existing.get("_rev", 1)) + 1
            created = int(existing.get("_created_at", now))
            owner_visitor = existing.get("_visitor") if scope == "user" else None
            doc = _encode(body, existing["_id"], rev, created, now, owner_visitor)
            col.replace_one({"_id": existing["_id"]}, doc)
        return {"id": doc_id, "rev": rev, "updated_at": now}

    def delete(
        self,
        artifact_id: str,
        scope: str,
        collection: str,
        doc_id: str,
        visitor_id: str | None = None,
    ) -> bool:
        col = self._col(artifact_id, scope, check_collection(collection))
        doc_id = check_doc_id(doc_id)
        if scope == "user" and visitor_id is None:
            raise DataError("visitor_id is required for user scope")
        with self._lock:
            existing = self._find_existing(col, scope, doc_id, visitor_id)
            if existing is None:
                return False
            res = col.delete_one({"_id": existing["_id"]})
        return getattr(res, "deleted_count", 0) > 0

    # ---- reset / drop --------------------------------------------------
    def reset(
        self,
        artifact_id: str,
        scope: str | None = None,
        collection: str | None = None,
        visitor_id: str | None = None,
    ) -> int:
        """Reset: whole artifact (scope=None), one store, one collection, or one visitor's docs."""
        if collection is not None:
            check_collection(collection)
        db = self._db(artifact_id)
        deleted = 0
        with self._lock:
            if scope is None and collection is None and visitor_id is None:
                try:
                    names = list(db.list_collection_names())
                except Exception:
                    names = []
                for physical in names:
                    deleted += db[physical].count_documents({})
                self._client.drop_database(f"a_{artifact_id}")
                return deleted
            scopes = [scope] if scope in PREFIX else list(PREFIX)
            for sc in scopes:
                if collection is not None:
                    phys = [PREFIX[sc] + collection]
                else:
                    try:
                        phys = [n for n in db.list_collection_names() if n.startswith(PREFIX[sc])]
                    except Exception:
                        phys = []
                for physical in phys:
                    col = db[physical]
                    if visitor_id is not None:
                        res = col.delete_many({"_visitor": visitor_id})
                        deleted += getattr(res, "deleted_count", 0)
                    else:
                        deleted += col.count_documents({})
                        col.drop()
        return deleted

    def drop_artifact(self, artifact_id: str) -> int:
        deleted = self.reset(artifact_id)
        with self._lock:
            try:
                self._client.drop_database(f"a_{artifact_id}")
            except Exception:
                pass
        return deleted

    def visitor_doc_counts(self, artifact_id: str, visitors: Iterator[dict[str, Any]]) -> dict[str, int]:
        db = self._db(artifact_id)
        counts: dict[str, int] = {}
        with self._lock:
            try:
                names = [n for n in db.list_collection_names() if n.startswith(PREFIX["user"])]
            except Exception:
                names = []
            for v in visitors:
                vid = v["id"]
                total = 0
                for physical in names:
                    total += db[physical].count_documents({"_visitor": vid})
                counts[vid] = total
        return counts

    def collection_doc_counts(self, artifact_id: str) -> dict[str, int]:
        """Per-collection total document counts (both stores), for admin summaries."""
        db = self._db(artifact_id)
        out: dict[str, int] = {}
        with self._lock:
            try:
                names = list(db.list_collection_names())
            except Exception:
                names = []
            for n in names:
                out[n] = db[n].count_documents({})
        return out


class ConflictError(Exception):
    def __init__(self, current_rev: int):
        super().__init__("rev conflict")
        self.current_rev = current_rev


class QuotaError(Exception):
    pass
