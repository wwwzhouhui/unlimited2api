"""Admin endpoints: upstream keys, proxy keys, settings, password."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_config_returns_masked_upstream_keys(client: TestClient, admin_headers: dict) -> None:
    r = client.post(
        "/admin/api/upstream-keys",
        headers=admin_headers,
        json={"key_value": "ua_supersecret_upstream_key_value_xyz", "label": "test"},
    )
    assert r.status_code == 200, r.text
    cfg = r.json()
    assert cfg["upstream_keys"]["count"] == 1
    # Masked form must not contain the full key.
    masked = cfg["upstream_keys"]["items"][0]["masked"]
    assert "ua_supersecret_upstream_key_value_xyz" not in masked
    assert masked.startswith("ua_superse")


def test_proxy_keys_visible_in_plaintext(client: TestClient, admin_headers: dict) -> None:
    r = client.post(
        "/admin/api/proxy-keys",
        headers=admin_headers,
        json={"key_value": "sk-my-custom-proxy", "label": "laptop"},
    )
    assert r.status_code == 200
    cfg = r.json()
    item = cfg["proxy_keys"]["items"][0]
    assert item["key_value"] == "sk-my-custom-proxy"
    assert item["label"] == "laptop"


def test_generate_proxy_key(client: TestClient, admin_headers: dict) -> None:
    r = client.post("/admin/api/proxy-keys/generate", headers=admin_headers)
    assert r.status_code == 200
    key = r.json()["key"]
    assert key.startswith("sk-u2a-")
    assert len(key) > 20


def test_upstream_key_crud(client: TestClient, admin_headers: dict) -> None:
    # create
    r = client.post(
        "/admin/api/upstream-keys",
        headers=admin_headers,
        json={"key_value": "ua_crud_test"},
    )
    key_id = r.json()["upstream_keys"]["items"][0]["id"]

    # patch (disable)
    r = client.patch(
        f"/admin/api/upstream-keys/{key_id}",
        headers=admin_headers,
        json={"enabled": False},
    )
    assert r.status_code == 200
    item = r.json()["upstream_keys"]["items"][0]
    assert item["enabled"] is False

    # delete
    r = client.delete(f"/admin/api/upstream-keys/{key_id}", headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["upstream_keys"]["count"] == 0


def test_settings_roundtrip(client: TestClient, admin_headers: dict) -> None:
    r = client.put(
        "/admin/api/settings",
        headers=admin_headers,
        json={"proxy_auth_enabled": False, "log_retention_days": 7},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["proxy_auth_enabled"] is False
    assert body["log_retention_days"] == 7


def test_password_change(client: TestClient, admin_headers: dict) -> None:
    r = client.put(
        "/admin/api/password",
        headers=admin_headers,
        json={"old_password": "admin123", "new_password": "newSecretPass1"},
    )
    assert r.status_code == 200
    # Old password should now fail
    r2 = client.post(
        "/admin/api/login",
        json={"username": "admin", "password": "admin123"},
    )
    assert r2.status_code == 401
    # New password works
    r3 = client.post(
        "/admin/api/login",
        json={"username": "admin", "password": "newSecretPass1"},
    )
    assert r3.status_code == 200


def test_password_change_rejects_short(client: TestClient, admin_headers: dict) -> None:
    r = client.put(
        "/admin/api/password",
        headers=admin_headers,
        json={"old_password": "admin123", "new_password": "short"},
    )
    assert r.status_code >= 400


def test_stats_returns_expected_shape(client: TestClient, admin_headers: dict) -> None:
    r = client.get("/admin/api/stats", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    for key in (
        "total_requests",
        "success_rate",
        "avg_latency_ms",
        "upstream_keys",
        "proxy_keys",
        "upstream_cooling",
    ):
        assert key in body
