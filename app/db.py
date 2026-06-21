"""SQLite connection factory and schema bootstrap.

All persistence goes through ``data/app.db`` (path can be overridden by the
``DATA_DIR`` setting). The DB uses WAL mode for concurrent reads while the
admin UI is open alongside live proxy traffic.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from threading import local

from app.config import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    password_is_default INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS upstream_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key_value TEXT NOT NULL UNIQUE,
    label TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    fail_count INTEGER NOT NULL DEFAULT 0,
    cooldown_until REAL NOT NULL DEFAULT 0,
    last_used_at REAL,
    last_error TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_upstream_enabled
    ON upstream_keys(enabled, cooldown_until);

CREATE TABLE IF NOT EXISTS proxy_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key_value TEXT NOT NULL UNIQUE,
    label TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    last_used_at REAL
);
CREATE INDEX IF NOT EXISTS idx_proxy_value ON proxy_keys(key_value);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS request_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    client_ip TEXT,
    proxy_key_id INTEGER REFERENCES proxy_keys(id),
    proxy_key_label TEXT,
    upstream_key_id INTEGER REFERENCES upstream_keys(id),
    upstream_key_label TEXT,
    endpoint TEXT NOT NULL,
    method TEXT NOT NULL,
    model TEXT,
    status_code INTEGER NOT NULL,
    duration_ms INTEGER,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    stream INTEGER NOT NULL DEFAULT 0,
    upstream_retries INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_logs_ts ON request_logs(ts DESC);
CREATE INDEX IF NOT EXISTS idx_logs_endpoint ON request_logs(endpoint, ts DESC);
CREATE INDEX IF NOT EXISTS idx_logs_status ON request_logs(status_code);
"""

_state = local()


def db_path() -> Path:
    data_dir = Path(get_settings().data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "app.db"


def get_conn() -> sqlite3.Connection:
    """Return a thread-local sqlite connection configured for safe concurrent use."""
    conn = getattr(_state, "conn", None)
    if conn is None:
        conn = sqlite3.connect(
            str(db_path()),
            isolation_level=None,            # autocommit; we manage tx explicitly
            check_same_thread=False,
            timeout=30.0,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=30000;")
        _state.conn = conn
    return conn


def init_db() -> None:
    """Idempotent schema bootstrap. Safe to call at startup and from tests."""
    conn = get_conn()
    conn.executescript(SCHEMA)


def close_conn() -> None:
    conn = getattr(_state, "conn", None)
    if conn is not None:
        conn.close()
        _state.conn = None


def reset_for_tests(path: Path) -> None:
    """Point the thread-local connection at ``path`` (used by the test suite)."""
    close_conn()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path),
        isolation_level=None,
        check_same_thread=False,
        timeout=30.0,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=MEMORY;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=30000;")
    _state.conn = conn
    conn.executescript(SCHEMA)
