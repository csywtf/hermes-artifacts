"""Runtime configuration for artifactd (all from the environment)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    data_dir: Path
    admin_token: str
    cookie_secret: str
    public_origin: str = "https://eris-artifacts.csy.wtf"
    cookie_secure: bool = True

    max_artifact_bytes: int = 2 * 1024 * 1024
    max_doc_bytes: int = 256 * 1024
    max_docs_per_artifact: int = 10_000
    max_total_bytes_per_artifact: int = 50 * 1024 * 1024
    max_shares_per_artifact: int = 50
    max_visitors_per_artifact: int = 2_000

    default_limit: int = 50
    max_limit: int = 200

    owner_session_seconds: int = 30 * 24 * 3600
    visitor_session_seconds: int = 365 * 24 * 3600
    # Hermes web app origin used for owner sign-in; derived from public_origin when unset
    hermes_origin: str = ""
    audit_retention_days: int = 365
    audit_record_ip: bool = True

    # public: viewer listener; admin: admin listener (bind addresses)
    viewer_host: str = "0.0.0.0"
    viewer_port: int = 9132
    admin_host: str = "127.0.0.1"
    admin_port: int = 9131

    def hermes_login_origin(self) -> str:
        """Origin of the Hermes web app that authenticates the owner.

        Set ARTIFACTS_HERMES_ORIGIN to override. Default: the public origin with an
        `eris-artifacts.` host label replaced by `eris.` (e.g.
        https://eris-artifacts.csy.wtf -> https://eris.csy.wtf).
        """
        if self.hermes_origin:
            return self.hermes_origin.rstrip("/")
        from urllib.parse import urlsplit

        parts = urlsplit(self.public_origin)
        host = parts.hostname or ""
        if host.startswith("eris-artifacts."):
            host = "eris." + host[len("eris-artifacts."):]
        netloc = host + (f":{parts.port}" if parts.port else "")
        return f"{parts.scheme}://{netloc}"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "artifacts.db"

    @property
    def contents_dir(self) -> Path:
        return self.data_dir / "contents"

    @property
    def monty_dir(self) -> Path:
        return self.data_dir / "montydb"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.contents_dir.mkdir(parents=True, exist_ok=True)
        self.monty_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls) -> "Config":
        data_dir = Path(os.environ.get("ARTIFACTS_DATA_DIR", "/data")).expanduser()
        origin = os.environ.get("ARTIFACTS_PUBLIC_ORIGIN", "https://eris-artifacts.csy.wtf").rstrip("/")
        admin_token = os.environ.get("ARTIFACTS_ADMIN_TOKEN", "").strip()
        if not admin_token:
            raise SystemExit("ARTIFACTS_ADMIN_TOKEN must be set")
        cookie_secret = os.environ.get("ARTIFACTS_COOKIE_SECRET", "").strip()
        if not cookie_secret:
            raise SystemExit("ARTIFACTS_COOKIE_SECRET must be set")
        return cls(
            data_dir=data_dir,
            admin_token=admin_token,
            cookie_secret=cookie_secret,
            public_origin=origin,
            cookie_secure=os.environ.get("ARTIFACTS_COOKIE_SECURE", "").strip().lower()
            not in ("0", "false", "no", "off")
            if os.environ.get("ARTIFACTS_COOKIE_SECURE", "").strip()
            else origin.startswith("https://"),
            max_doc_bytes=_int("ARTIFACTS_MAX_DOC_BYTES", cls.max_doc_bytes),
            max_docs_per_artifact=_int("ARTIFACTS_MAX_DOCS", cls.max_docs_per_artifact),
            max_total_bytes_per_artifact=_int("ARTIFACTS_MAX_TOTAL_BYTES", cls.max_total_bytes_per_artifact),
            owner_session_seconds=_int("ARTIFACTS_OWNER_SESSION_SECONDS", cls.owner_session_seconds),
            hermes_origin=os.environ.get("ARTIFACTS_HERMES_ORIGIN", "").strip(),
            viewer_host=os.environ.get("ARTIFACTS_VIEWER_HOST", cls.viewer_host),
            viewer_port=_int("ARTIFACTS_VIEWER_PORT", cls.viewer_port),
            admin_host=os.environ.get("ARTIFACTS_ADMIN_HOST", cls.admin_host),
            admin_port=_int("ARTIFACTS_ADMIN_PORT", cls.admin_port),
        )
