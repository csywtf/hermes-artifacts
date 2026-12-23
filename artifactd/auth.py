"""Signed cookies + bearer checks for artifactd (stdlib only)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

COOKIE_NAME = "art_sess"


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    body = _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64e(sig)}"


def verify_payload(token: str, secret: str, now: int | None = None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    body, sig = token.split(".", 1)
    expected = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    try:
        given = _b64d(sig)
    except Exception:
        return None
    if not hmac.compare_digest(expected, given):
        return None
    try:
        payload = json.loads(_b64d(body).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or exp < (now if now is not None else time.time()):
        return None
    return payload


def owner_session_token(secret: str, ttl_seconds: int) -> str:
    return sign_payload({"role": "owner", "exp": int(time.time()) + int(ttl_seconds)}, secret)


def visitor_session_token(
    secret: str,
    artifact_id: str,
    visitor_id: str,
    link_id: str,
    ttl_seconds: int,
) -> str:
    return sign_payload(
        {
            "role": "visitor",
            "artifact_id": artifact_id,
            "visitor_id": visitor_id,
            "link_id": link_id,
            "exp": int(time.time()) + int(ttl_seconds),
        },
        secret,
    )


def hash_secret(value: str) -> str:
    """Hash a share token or visitor secret for storage/lookup."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_ip(ip: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{ip}".encode("utf-8")).hexdigest()[:32]


def new_id(prefix: str, nbytes: int = 8) -> str:
    return f"{prefix}_{secrets.token_hex(nbytes)}"


def new_share_token() -> str:
    return secrets.token_urlsafe(32)


def new_visitor_secret() -> str:
    return secrets.token_urlsafe(32)
