"""Key rotation: round-robin distribution, cooldown on 429, all-cooled = 503."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi import HTTPException

from app import key_rotation
from app.store import UpstreamKeys


@pytest.fixture(autouse=True)
def _reset_cursor():
    key_rotation.reset_cursor()
    yield
    key_rotation.reset_cursor()


def test_round_robin_distribution(data_dir) -> None:
    UpstreamKeys.add("ua_aaa")
    UpstreamKeys.add("ua_bbb")
    UpstreamKeys.add("ua_ccc")

    seen = [asyncio.run(key_rotation.acquire_upstream_key()).key_value for _ in range(6)]
    # Round robin should yield each key exactly twice in 6 acquisitions.
    assert seen.count("ua_aaa") == 2
    assert seen.count("ua_bbb") == 2
    assert seen.count("ua_ccc") == 2


def test_429_marks_cooldown_and_skips(data_dir) -> None:
    UpstreamKeys.add("ua_first")
    UpstreamKeys.add("ua_second")

    a1 = asyncio.run(key_rotation.acquire_upstream_key())
    assert a1.key_value == "ua_first"
    # Simulate 429 from upstream.
    key_rotation.report_failure(a1.key_id, status_code=429, error="rate limited")

    # First is cooling; next acquire must skip to second.
    a2 = asyncio.run(key_rotation.acquire_upstream_key())
    assert a2.key_value == "ua_second"

    # The DB row reflects cooldown.
    first = UpstreamKeys.get(a1.key_id)
    assert first.cooldown_until > time.time()
    assert first.fail_count == 1


def test_report_success_resets_state(data_dir) -> None:
    UpstreamKeys.add("ua_x")
    a = asyncio.run(key_rotation.acquire_upstream_key())
    key_rotation.report_failure(a.key_id, status_code=500, error="boom")
    assert UpstreamKeys.get(a.key_id).fail_count == 1
    key_rotation.report_success(a.key_id)
    refreshed = UpstreamKeys.get(a.key_id)
    assert refreshed.fail_count == 0
    assert refreshed.cooldown_until == 0


def test_4xx_does_not_cool_down(data_dir) -> None:
    UpstreamKeys.add("ua_only")
    a = asyncio.run(key_rotation.acquire_upstream_key())
    key_rotation.report_failure(a.key_id, status_code=400, error="bad request")
    refreshed = UpstreamKeys.get(a.key_id)
    # fail_count incremented so the failure is visible…
    assert refreshed.fail_count == 1
    # …but cooldown stays 0 so the key stays usable.
    assert refreshed.cooldown_until == 0
    # Next acquire returns the same key.
    nxt = asyncio.run(key_rotation.acquire_upstream_key())
    assert nxt.key_value == "ua_only"


def test_all_keys_cooldown_returns_503(data_dir) -> None:
    UpstreamKeys.add("ua_solo")
    a = asyncio.run(key_rotation.acquire_upstream_key())
    key_rotation.report_failure(a.key_id, status_code=503, error="down")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(key_rotation.acquire_upstream_key())
    assert exc.value.status_code == 503
