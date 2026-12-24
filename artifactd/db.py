"""SQLite helpers for artifactd's metadata store (artifacts.db)."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
  id              TEXT PRIMARY KEY,
  slug            TEXT NOT NULL UNIQUE,
  title           TEXT NOT NULL,
  description     TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'published',
  current_version INTEGER NOT NULL DEFAULT 0,
  created_at      INTEGER NOT NULL,
  updated_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS versions (
  artifact_id TEXT NOT NULL,
  version     INTEGER NOT NULL,
  sha256      TEXT NOT NULL,
  bytes       INTEGER NOT NULL,
  note        TEXT,
  created_at  INTEGER NOT NULL,
  PRIMARY KEY (artifact_id, version)
);

CREATE TABLE IF NOT EXISTS shares (
  id           TEXT PRIMARY KEY,
  artifact_id  TEXT NOT NULL,
  token_hash   TEXT NOT NULL UNIQUE,
  label        TEXT,
  created_at   INTEGER NOT NULL,
  expires_at   INTEGER,
  revoked_at   INTEGER,
  last_used_at INTEGER,
  uses         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS shares_artifact ON shares (artifact_id);

CREATE TABLE IF NOT EXISTS visitors (
  id            TEXT PRIMARY KEY,
  artifact_id   TEXT NOT NULL,
  share_id      TEXT NOT NULL,
  secret_hash   TEXT NOT NULL UNIQUE,
  created_at    INTEGER NOT NULL,
  last_seen_at  INTEGER,
  expires_at    INTEGER,
  revoked_at    INTEGER,
  user_agent    TEXT
);
CREATE INDEX IF NOT EXISTS visitors_artifact ON visitors (artifact_id);
CREATE INDEX IF NOT EXISTS visitors_share ON visitors (share_id);

CREATE TABLE IF NOT EXISTS owner_codes (
  code_hash   TEXT PRIMARY KEY,
  artifact_id TEXT NOT NULL,
  created_at  INTEGER NOT NULL,
  expires_at  INTEGER NOT NULL,
  used_at     INTEGER
);

CREATE TABLE IF NOT EXISTS events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          INTEGER NOT NULL,
  artifact_id TEXT,
  kind        TEXT NOT NULL,
  actor       TEXT NOT NULL,
  visitor_id  TEXT,
  share_id    TEXT,
  ip_hash     TEXT,
  detail      TEXT
);
CREATE INDEX IF NOT EXISTS events_artifact_ts ON events (artifact_id, ts DESC);
CREATE INDEX IF NOT EXISTS events_kind_ts ON events (kind, ts DESC);
"""


def init_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
