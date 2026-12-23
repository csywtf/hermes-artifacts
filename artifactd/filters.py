"""Bounded MongoDB-style filter validation (SPEC §5.4).

The artifactd API accepts a structured JSON filter, never a query string.
Everything is validated here before it can reach MontyDB: a whitelist of
operators, bounded nesting/size/array length, and safe field paths.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_FILTER_BYTES = 4096
MAX_DEPTH = 6
MAX_TOP_KEYS = 8
MAX_IN_VALUES = 200
MAX_PATH_SEGMENTS = 4
MAX_STRING = 256
MAX_SORT_KEYS = 5
MAX_SKIP = 10_000

FIELD_OPS = {"$eq", "$ne", "$gt", "$gte", "$lt", "$lte", "$in", "$nin", "$exists", "$not"}
LOGICAL_OPS = {"$and", "$or", "$nor"}
_SEGMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FilterError(ValueError):
    """Raised when a filter/sort/options object violates the dialect."""


def _err(msg: str) -> FilterError:
    return FilterError(f"invalid filter: {msg}")


def _is_scalar(value: Any) -> bool:
    if value is None or isinstance(value, (bool, int, float)):
        return True
    return isinstance(value, str)


def _check_scalar(value: Any, where: str) -> None:
    if not _is_scalar(value):
        raise _err(f"{where} must be a scalar JSON value")
    if isinstance(value, float):
        import math

        if math.isnan(value) or math.isinf(value):
            raise _err(f"{where} must be a finite number")
    if isinstance(value, str) and len(value) > MAX_STRING:
        raise _err(f"{where} string longer than {MAX_STRING} chars")


def _check_field_path(path: str, *, sort: bool = False) -> list[str]:
    if not isinstance(path, str) or not path:
        raise _err("field paths must be non-empty strings")
    if len(path) > 128:
        raise _err("field path longer than 128 chars")
    if sort and path == "_id":
        return ["_id"]
    segments = path.split(".")
    if len(segments) > MAX_PATH_SEGMENTS:
        raise _err(f"field path '{path}' has more than {MAX_PATH_SEGMENTS} segments")
    for seg in segments:
        if len(seg) > 64:
            raise _err(f"bad field path segment {seg[:20]!r}...")
        if not _SEGMENT_RE.match(seg):
            raise _err(f"bad field path segment {seg!r}")
        if seg.startswith("_"):
            raise _err("fields starting with '_' are reserved")
    return segments


def _validate_op_dict(ops: Any, where: str) -> dict[str, Any]:
    if not isinstance(ops, dict) or not ops:
        raise _err(f"{where} must be a non-empty operator object")
    out: dict[str, Any] = {}
    for op, value in ops.items():
        if op not in FIELD_OPS:
            raise _err(f"operator {op!r} is not allowed")
        if op == "$in" or op == "$nin":
            if not isinstance(value, list):
                raise _err(f"{op} takes an array")
            if len(value) > MAX_IN_VALUES:
                raise _err(f"{op} accepts at most {MAX_IN_VALUES} values")
            for i, v in enumerate(value):
                _check_scalar(v, f"{where}.{op}[{i}]")
            out[op] = list(value)
        elif op == "$exists":
            if not isinstance(value, bool):
                raise _err("$exists takes a boolean")
            out[op] = value
        elif op == "$not":
            if not isinstance(value, dict) or not value:
                raise _err("$not takes a non-empty operator object")
            if any(k == "$not" for k in value):
                raise _err("nested $not is not allowed")
            out[op] = _validate_op_dict(value, f"{where}.$not")
        else:
            _check_scalar(value, f"{where}.{op}")
            out[op] = value
    return out


def _validate_filter(obj: Any, depth: int) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise _err("filter must be a JSON object")
    if depth > MAX_DEPTH:
        raise _err(f"nesting deeper than {MAX_DEPTH}")
    if len(obj) > MAX_TOP_KEYS:
        raise _err(f"more than {MAX_TOP_KEYS} keys at one level")
    out: dict[str, Any] = {}
    for key, value in obj.items():
        if not isinstance(key, str) or not key:
            raise _err("keys must be non-empty strings")
        if key in LOGICAL_OPS:
            if not isinstance(value, list) or not value:
                raise _err(f"{key} takes a non-empty array of filters")
            if len(value) > MAX_TOP_KEYS:
                raise _err(f"{key} accepts at most {MAX_TOP_KEYS} clauses")
            out[key] = [_validate_filter(item, depth + 1) for item in value]
            continue
        if key.startswith("$"):
            raise _err(f"operator {key!r} is not allowed (only $and/$or/$nor at top level)")
        _check_field_path(key)
        if isinstance(value, dict):
            out[key] = _validate_op_dict(value, key)
        else:
            _check_scalar(value, key)
            out[key] = value
    return out


def validate_filter(obj: Any) -> dict[str, Any]:
    """Validate a filter object and return a cleaned copy (or raise FilterError)."""
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        raise _err("filter must be a JSON object")
    try:
        size = len(json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError):
        raise _err("filter is not JSON-serializable") from None
    if size > MAX_FILTER_BYTES:
        raise _err(f"filter larger than {MAX_FILTER_BYTES} bytes")
    return _validate_filter(obj, 1)


def validate_sort(sort: Any) -> list[tuple[str, int]]:
    """Validate `sort` and return a list of (field, direction)."""
    if sort is None:
        return []
    if isinstance(sort, dict):
        sort = [{k: v} for k, v in sort.items()]
    if not isinstance(sort, list):
        raise _err("sort must be an array of {field: 1|-1}")
    if len(sort) > MAX_SORT_KEYS:
        raise _err(f"sort accepts at most {MAX_SORT_KEYS} keys")
    out: list[tuple[str, int]] = []
    for item in sort:
        if not isinstance(item, dict) or len(item) != 1:
            raise _err("each sort entry must be {field: 1|-1}")
        (field, direction), = item.items()
        _check_field_path(field, sort=True)
        if direction not in (1, -1):
            raise _err("sort direction must be 1 or -1")
        out.append((field, direction))
    return out


def validate_limit(value: Any, default: int = 50, maximum: int = 200) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise _err("limit must be an integer")
    if value < 1 or value > maximum:
        raise _err(f"limit must be between 1 and {maximum}")
    return value


def validate_skip(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise _err("skip must be an integer")
    if value < 0 or value > MAX_SKIP:
        raise _err(f"skip must be between 0 and {MAX_SKIP}")
    return value
