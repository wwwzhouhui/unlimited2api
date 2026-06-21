"""The ASGI logging wrapper records metadata for each proxied request."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.store import ProxyKeys, RequestLogStore, SettingsStore, UpstreamKeys


def test_request_to_health_is_skipped(client: TestClient) -> None:
    # /health is in the skip list — no row created.
    client.get("/health")
    _, total = RequestLogStore.list(limit=10)
    assert total == 0


def test_unauthorized_request_is_logged(client: TestClient) -> None:
    SettingsStore.set("proxy_auth_enabled", "1")
    r = client.get("/v1/models", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    items, _ = RequestLogStore.list(limit=10)
    assert any(item["endpoint"] == "/v1/models" and item["status_code"] == 401 for item in items)


def test_request_log_records_status_and_endpoint(client: TestClient, admin_headers: dict) -> None:
    # Set up a proxy key + an upstream key so /v1/models doesn't 401 before logging kicks in.
    ProxyKeys.add("sk_logging_test")
    UpstreamKeys.add("ua_logging_test")
    # /v1/models will try to call upstream — that may fail, but the log row should still exist.
    r = client.get("/v1/models", headers={"Authorization": "Bearer sk_logging_test"})
    # whatever status code, we should have a log row.
    items, _ = RequestLogStore.list(limit=10)
    assert any(item["endpoint"] == "/v1/models" for item in items)
    # The 401 path also logs.
    matched = [item for item in items if item["endpoint"] == "/v1/models"]
    assert matched[0]["proxy_key_label"] is None or isinstance(matched[0]["proxy_key_label"], str)
    assert matched[0]["method"] == "GET"


def test_401_is_logged(client: TestClient) -> None:
    # With proxy auth enabled and no proxy key configured, /v1/models returns 401.
    # The log middleware still records the attempt.
    SettingsStore.set("proxy_auth_enabled", "1")
    r = client.get("/v1/models", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    items, _ = RequestLogStore.list(limit=10)
    assert any(item["endpoint"] == "/v1/models" and item["status_code"] == 401 for item in items)


def test_logs_endpoint_paginates(client: TestClient, admin_headers: dict) -> None:
    # Insert some fake rows directly so pagination is deterministic.
    for i in range(5):
        RequestLogStore.insert(
            ts=time.time(),
            client_ip="127.0.0.1",
            proxy_key_id=None,
            proxy_key_label=None,
            upstream_key_id=None,
            upstream_key_label=None,
            endpoint=f"/v1/test/{i}",
            method="POST",
            model=None,
            status_code=200,
            duration_ms=10,
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            stream=False,
            upstream_retries=0,
            error=None,
        )
    r = client.get("/admin/api/logs?limit=2&offset=0", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 2
    assert body["total"] == 5
