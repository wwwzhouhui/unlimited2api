"""All SQL access goes through this module.

The store layer is intentionally synchronous: SQLite with WAL mode handles
concurrent reads comfortably, and writes are short. The FastAPI handlers
await nothing here — the data layer runs in the event loop's thread, which
is fine because sqlite operations are sub-millisecond.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Iterable

from app.config import Settings
from app.db import get_conn
from app.security import hash_password

DEFAULT_ADMIN_USERNAME = "admin"
DEFAULT_ADMIN_PASSWORD = "admin123"

MIGRATED_FLAG = "_migrated_from_env"


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class UpstreamKey:
    id: int
    key_value: str
    label: str | None
    enabled: bool
    fail_count: int
    cooldown_until: float
    last_used_at: float | None
    last_error: str | None
    created_at: float


@dataclass
class ProxyKey:
    id: int
    key_value: str
    label: str | None
    enabled: bool
    created_at: float
    last_used_at: float | None


@dataclass
class AdminRecord:
    username: str
    password_hash: str
    password_is_default: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _row_to_upstream(row) -> UpstreamKey:
    return UpstreamKey(
        id=row["id"],
        key_value=row["key_value"],
        label=row["label"],
        enabled=bool(row["enabled"]),
        fail_count=row["fail_count"],
        cooldown_until=row["cooldown_until"],
        last_used_at=row["last_used_at"],
        last_error=row["last_error"],
        created_at=row["created_at"],
    )


def _row_to_proxy(row) -> ProxyKey:
    return ProxyKey(
        id=row["id"],
        key_value=row["key_value"],
        label=row["label"],
        enabled=bool(row["enabled"]),
        created_at=row["created_at"],
        last_used_at=row["last_used_at"],
    )


def mask_key(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 14:
        return value
    return f"{value[:10]}...{value[-6:]}"


# ---------------------------------------------------------------------------
# Upstream keys
# ---------------------------------------------------------------------------

class UpstreamKeys:
    @staticmethod
    def list() -> list[UpstreamKey]:
        cur = get_conn().execute("SELECT * FROM upstream_keys ORDER BY id ASC")
        return [_row_to_upstream(r) for r in cur.fetchall()]

    @staticmethod
    def list_enabled_for_rotation() -> list[UpstreamKey]:
        """Return enabled keys, regardless of cooldown — caller filters by cooldown."""
        cur = get_conn().execute(
            "SELECT * FROM upstream_keys WHERE enabled = 1 ORDER BY id ASC"
        )
        return [_row_to_upstream(r) for r in cur.fetchall()]

    @staticmethod
    def get(key_id: int) -> UpstreamKey | None:
        cur = get_conn().execute("SELECT * FROM upstream_keys WHERE id = ?", (key_id,))
        row = cur.fetchone()
        return _row_to_upstream(row) if row else None

    @staticmethod
    def add(key_value: str, label: str | None = None) -> UpstreamKey:
        now = time.time()
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO upstream_keys (key_value, label, enabled, created_at) "
                "VALUES (?, ?, 1, ?)",
                (key_value, label, now),
            )
        except Exception as exc:  # UNIQUE violation etc.
            raise ValueError(f"上游 Key 已存在或无效：{exc}") from exc
        row = conn.execute(
            "SELECT * FROM upstream_keys WHERE key_value = ?", (key_value,)
        ).fetchone()
        return _row_to_upstream(row)

    @staticmethod
    def update(
        key_id: int,
        *,
        enabled: bool | None = None,
        label: str | None = None,
        reset_cooldown: bool = False,
    ) -> UpstreamKey | None:
        conn = get_conn()
        sets: list[str] = []
        args: list[Any] = []
        if enabled is not None:
            sets.append("enabled = ?")
            args.append(1 if enabled else 0)
        if label is not None:
            sets.append("label = ?")
            args.append(label)
        if reset_cooldown:
            sets.append("fail_count = 0")
            sets.append("cooldown_until = 0")
            sets.append("last_error = NULL")
        if not sets:
            return UpstreamKeys.get(key_id)
        args.append(key_id)
        conn.execute(f"UPDATE upstream_keys SET {', '.join(sets)} WHERE id = ?", args)
        return UpstreamKeys.get(key_id)

    @staticmethod
    def delete(key_id: int) -> bool:
        cur = get_conn().execute("DELETE FROM upstream_keys WHERE id = ?", (key_id,))
        return cur.rowcount > 0

    @staticmethod
    def mark_used(key_id: int, *, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        get_conn().execute(
            "UPDATE upstream_keys SET last_used_at = ? WHERE id = ?", (ts, key_id)
        )

    @staticmethod
    def report_failure(
        key_id: int, *, cooldown_until: float, last_error: str
    ) -> None:
        get_conn().execute(
            "UPDATE upstream_keys "
            "SET fail_count = fail_count + 1, cooldown_until = ?, last_error = ? "
            "WHERE id = ?",
            (cooldown_until, last_error[:500], key_id),
        )

    @staticmethod
    def report_success(key_id: int) -> None:
        get_conn().execute(
            "UPDATE upstream_keys "
            "SET fail_count = 0, cooldown_until = 0, last_error = NULL "
            "WHERE id = ?",
            (key_id,),
        )


# ---------------------------------------------------------------------------
# Proxy keys
# ---------------------------------------------------------------------------

class ProxyKeys:
    @staticmethod
    def list() -> list[ProxyKey]:
        cur = get_conn().execute("SELECT * FROM proxy_keys ORDER BY id ASC")
        return [_row_to_proxy(r) for r in cur.fetchall()]

    @staticmethod
    def find_active(key_value: str) -> ProxyKey | None:
        cur = get_conn().execute(
            "SELECT * FROM proxy_keys WHERE key_value = ? AND enabled = 1",
            (key_value,),
        )
        row = cur.fetchone()
        return _row_to_proxy(row) if row else None

    @staticmethod
    def get(key_id: int) -> ProxyKey | None:
        cur = get_conn().execute("SELECT * FROM proxy_keys WHERE id = ?", (key_id,))
        row = cur.fetchone()
        return _row_to_proxy(row) if row else None

    @staticmethod
    def add(key_value: str, label: str | None = None) -> ProxyKey:
        now = time.time()
        conn = get_conn()
        try:
            conn.execute(
                "INSERT INTO proxy_keys (key_value, label, enabled, created_at) "
                "VALUES (?, ?, 1, ?)",
                (key_value, label, now),
            )
        except Exception as exc:
            raise ValueError(f"代理 Key 已存在或无效：{exc}") from exc
        row = conn.execute(
            "SELECT * FROM proxy_keys WHERE key_value = ?", (key_value,)
        ).fetchone()
        return _row_to_proxy(row)

    @staticmethod
    def update(
        key_id: int, *, enabled: bool | None = None, label: str | None = None
    ) -> ProxyKey | None:
        sets: list[str] = []
        args: list[Any] = []
        if enabled is not None:
            sets.append("enabled = ?")
            args.append(1 if enabled else 0)
        if label is not None:
            sets.append("label = ?")
            args.append(label)
        if not sets:
            return ProxyKeys.get(key_id)
        args.append(key_id)
        get_conn().execute(
            f"UPDATE proxy_keys SET {', '.join(sets)} WHERE id = ?", args
        )
        return ProxyKeys.get(key_id)

    @staticmethod
    def delete(key_id: int) -> bool:
        cur = get_conn().execute("DELETE FROM proxy_keys WHERE id = ?", (key_id,))
        return cur.rowcount > 0

    @staticmethod
    def mark_used(key_id: int, *, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        get_conn().execute(
            "UPDATE proxy_keys SET last_used_at = ? WHERE id = ?", (ts, key_id)
        )


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

class SettingsStore:
    DEFAULTS: dict[str, str] = {
        "proxy_auth_enabled": "1",
        "log_retention_days": "30",
        "default_upstream_label": "",
    }

    @staticmethod
    def get(key: str, default: str | None = None) -> str | None:
        cur = get_conn().execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        )
        row = cur.fetchone()
        if row is not None:
            return row["value"]
        if default is not None:
            return default
        return SettingsStore.DEFAULTS.get(key)

    @staticmethod
    def set(key: str, value: str) -> None:
        get_conn().execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    @staticmethod
    def snapshot() -> dict[str, str]:
        snap = dict(SettingsStore.DEFAULTS)
        cur = get_conn().execute("SELECT key, value FROM settings")
        for row in cur.fetchall():
            snap[row["key"]] = row["value"]
        return snap

    @staticmethod
    def proxy_auth_enabled() -> bool:
        return SettingsStore.get("proxy_auth_enabled") == "1"

    @staticmethod
    def log_retention_days() -> int:
        try:
            return int(SettingsStore.get("log_retention_days") or "30")
        except (TypeError, ValueError):
            return 30


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

class AdminStore:
    @staticmethod
    def get() -> AdminRecord | None:
        row = get_conn().execute("SELECT * FROM admin WHERE id = 1").fetchone()
        if not row:
            return None
        return AdminRecord(
            username=row["username"],
            password_hash=row["password_hash"],
            password_is_default=bool(row["password_is_default"]),
        )

    @staticmethod
    def upsert(
        *,
        username: str | None = None,
        password_hash: str | None = None,
        password_is_default: bool | None = None,
    ) -> AdminRecord:
        existing = AdminStore.get()
        if existing is None:
            get_conn().execute(
                "INSERT INTO admin (id, username, password_hash, password_is_default) "
                "VALUES (1, ?, ?, ?)",
                (
                    username or DEFAULT_ADMIN_USERNAME,
                    password_hash or hash_password(DEFAULT_ADMIN_PASSWORD),
                    1 if password_is_default else 0 if password_is_default is not None else 1,
                ),
            )
        else:
            sets: list[str] = []
            args: list[Any] = []
            if username is not None:
                sets.append("username = ?")
                args.append(username)
            if password_hash is not None:
                sets.append("password_hash = ?")
                args.append(password_hash)
            if password_is_default is not None:
                sets.append("password_is_default = ?")
                args.append(1 if password_is_default else 0)
            if sets:
                get_conn().execute(
                    f"UPDATE admin SET {', '.join(sets)} WHERE id = ?", [*args, 1]
                )
        return AdminStore.get()  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Request logs
# ---------------------------------------------------------------------------

class RequestLogStore:
    @staticmethod
    def insert(
        *,
        ts: float,
        client_ip: str | None,
        proxy_key_id: int | None,
        proxy_key_label: str | None,
        upstream_key_id: int | None,
        upstream_key_label: str | None,
        endpoint: str,
        method: str,
        model: str | None,
        status_code: int,
        duration_ms: int | None,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        total_tokens: int | None,
        stream: bool,
        upstream_retries: int,
        error: str | None,
    ) -> int:
        cur = get_conn().execute(
            """
            INSERT INTO request_logs (
                ts, client_ip, proxy_key_id, proxy_key_label,
                upstream_key_id, upstream_key_label, endpoint, method, model,
                status_code, duration_ms, prompt_tokens, completion_tokens,
                total_tokens, stream, upstream_retries, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts, client_ip, proxy_key_id, proxy_key_label,
                upstream_key_id, upstream_key_label, endpoint, method, model,
                status_code, duration_ms, prompt_tokens, completion_tokens,
                total_tokens, 1 if stream else 0, upstream_retries,
                error[:500] if error else None,
            ),
        )
        return int(cur.lastrowid or 0)

    @staticmethod
    def list(
        *,
        limit: int = 50,
        offset: int = 0,
        endpoint: str | None = None,
        status: str | None = None,
        since: float | None = None,
        q: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = []
        args: list[Any] = []
        if endpoint:
            where.append("endpoint = ?")
            args.append(endpoint)
        if status:
            if status == "success":
                where.append("status_code BETWEEN 200 AND 299")
            elif status == "client_error":
                where.append("status_code BETWEEN 400 AND 499")
            elif status == "server_error":
                where.append("status_code >= 500")
        if since is not None:
            where.append("ts >= ?")
            args.append(since)
        if q:
            where.append(
                "(model LIKE ? OR endpoint LIKE ? OR error LIKE ? OR client_ip LIKE ?)"
            )
            like = f"%{q}%"
            args.extend([like, like, like, like])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        total = get_conn().execute(
            f"SELECT COUNT(*) AS c FROM request_logs {clause}", args
        ).fetchone()["c"]
        rows = get_conn().execute(
            f"SELECT * FROM request_logs {clause} "
            "ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
            [*args, limit, offset],
        ).fetchall()
        return [dict(r) for r in rows], int(total)

    @staticmethod
    def stats() -> dict[str, Any]:
        now = time.time()
        day_ago = now - 86400
        row = get_conn().execute(
            """
            SELECT
                COUNT(*)                                              AS total,
                COALESCE(SUM(CASE WHEN status_code < 400 THEN 1 ELSE 0 END), 0) AS success,
                COALESCE(AVG(CASE WHEN duration_ms IS NOT NULL THEN duration_ms END), 0) AS avg_ms,
                COALESCE(SUM(prompt_tokens), 0)                       AS prompt,
                COALESCE(SUM(completion_tokens), 0)                   AS completion,
                COALESCE(SUM(total_tokens), 0)                        AS tokens
            FROM request_logs
            WHERE ts >= ?
            """,
            (day_ago,),
        ).fetchone()
        total = int(row["total"] or 0)
        success = int(row["success"] or 0)
        upstream_total = get_conn().execute(
            "SELECT COUNT(*) AS c FROM upstream_keys"
        ).fetchone()["c"]
        upstream_enabled = get_conn().execute(
            "SELECT COUNT(*) AS c FROM upstream_keys WHERE enabled = 1"
        ).fetchone()["c"]
        upstream_cooling = get_conn().execute(
            "SELECT COUNT(*) AS c FROM upstream_keys WHERE enabled = 1 AND cooldown_until > ?",
            (now,),
        ).fetchone()["c"]
        proxy_total = get_conn().execute(
            "SELECT COUNT(*) AS c FROM proxy_keys"
        ).fetchone()["c"]
        proxy_enabled = get_conn().execute(
            "SELECT COUNT(*) AS c FROM proxy_keys WHERE enabled = 1"
        ).fetchone()["c"]
        return {
            "window_seconds": 86400,
            "total_requests": total,
            "success_rate": (success / total) if total else 0.0,
            "avg_latency_ms": round(float(row["avg_ms"] or 0), 2),
            "prompt_tokens": int(row["prompt"] or 0),
            "completion_tokens": int(row["completion"] or 0),
            "total_tokens": int(row["tokens"] or 0),
            "upstream_keys": int(upstream_total),
            "upstream_enabled": int(upstream_enabled),
            "upstream_cooling": int(upstream_cooling),
            "proxy_keys": int(proxy_total),
            "proxy_enabled": int(proxy_enabled),
        }

    @staticmethod
    def prune(retention_days: int) -> int:
        cutoff = time.time() - retention_days * 86400
        cur = get_conn().execute(
            "DELETE FROM request_logs WHERE ts < ?", (cutoff,)
        )
        return cur.rowcount


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------

def migrate_from_env(settings: Settings) -> None:
    """Idempotent first-run migration: seed upstream/proxy keys and admin from .env.

    Guards on a settings-table flag so it only runs once per database file.
    """
    if SettingsStore.get(MIGRATED_FLAG) == "1":
        return

    if settings.unlimited_surf_api_key and not UpstreamKeys.list():
        UpstreamKeys.add(settings.unlimited_surf_api_key, label="env-imported")
    if settings.worker_api_key and not ProxyKeys.list():
        ProxyKeys.add(settings.worker_api_key, label="env-imported")

    if AdminStore.get() is None:
        AdminStore.upsert(
            username=DEFAULT_ADMIN_USERNAME,
            password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
            password_is_default=True,
        )

    SettingsStore.set(MIGRATED_FLAG, "1")


def endpoints_summary() -> list[str]:
    """Distinct endpoints recorded in logs — for the frontend filter dropdown."""
    rows = get_conn().execute(
        "SELECT DISTINCT endpoint FROM request_logs ORDER BY endpoint ASC"
    ).fetchall()
    return [r["endpoint"] for r in rows]
