"""Round-robin upstream-key selection with exponential-backoff cooldowns.

Concurrency model
----------------
* A single ``asyncio.Lock`` serialises ``acquire_upstream_key`` so concurrent
  requests land on different keys even though the cursor is in-memory.
* The cursor is rebuilt from the database on each acquire (cheap with WAL),
  so admin edits (add/disable/delete) take effect immediately.
* Failure accounting lives in SQLite so cooldowns survive restarts.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from fastapi import HTTPException, status

from app.store import UpstreamKeys

# Statuses that should mark a key as bad and skip to the next one.
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}

# Exponential backoff cap. cooldown = min(MAX, base * 2**fail_count)
COOLDOWN_BASE_SECONDS = 5
COOLDOWN_MAX_SECONDS = 60

_lock = asyncio.Lock()
_cursor = 0  # increments on every successful acquire; modulo len(keys)


@dataclass
class Acquisition:
    key_id: int
    key_value: str
    label: str | None


async def acquire_upstream_key() -> Acquisition:
    """Pick the next available upstream key. Raises 503 if none are usable."""
    global _cursor
    async with _lock:
        now = time.time()
        keys = [k for k in UpstreamKeys.list_enabled_for_rotation() if k.cooldown_until <= now]
        if not keys:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No upstream key available — all keys disabled or cooling down",
            )
        idx = _cursor % len(keys)
        _cursor = (_cursor + 1) % max(len(keys), 1)
        chosen = keys[idx]
        UpstreamKeys.mark_used(chosen.id, now=now)
        return Acquisition(key_id=chosen.id, key_value=chosen.key_value, label=chosen.label)


def report_success(key_id: int) -> None:
    UpstreamKeys.report_success(key_id)


def report_failure(key_id: int, *, status_code: int | None, error: str) -> None:
    """Account for a failed upstream call.

    5xx / 429 / transport errors trigger a cooldown; 4xx just increments
    fail_count so the metric is visible but the key stays usable.
    """
    retryable = (
        status_code is None
        or status_code in RETRYABLE_STATUSES
    )
    if retryable:
        current = UpstreamKeys.get(key_id)
        fail_count = (current.fail_count + 1) if current else 1
        cooldown = min(
            COOLDOWN_MAX_SECONDS,
            COOLDOWN_BASE_SECONDS * (2 ** max(0, fail_count - 1)),
        )
        UpstreamKeys.report_failure(
            key_id,
            cooldown_until=time.time() + cooldown,
            last_error=error,
        )
    else:
        UpstreamKeys.report_failure(key_id, cooldown_until=0, last_error=error)


def reset_cursor() -> None:
    """For tests: zero the in-memory cursor."""
    global _cursor
    _cursor = 0


def get_cursor() -> int:
    return _cursor
