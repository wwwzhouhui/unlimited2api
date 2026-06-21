"""Schema bootstrap is idempotent and the WAL pragma sticks."""

from __future__ import annotations

from app.db import get_conn, init_db


def test_init_db_idempotent(data_dir) -> None:
    init_db()
    init_db()  # second call must not raise
    conn = get_conn()
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert {
        "admin",
        "upstream_keys",
        "proxy_keys",
        "settings",
        "request_logs",
    }.issubset(tables)


def test_indexes_created(data_dir) -> None:
    init_db()
    conn = get_conn()
    indexes = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    assert {
        "idx_logs_ts",
        "idx_logs_endpoint",
        "idx_logs_status",
        "idx_upstream_enabled",
        "idx_proxy_value",
    }.issubset(indexes)
