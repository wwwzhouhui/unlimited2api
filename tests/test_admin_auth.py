"""Admin login flow: default creds succeed, wrong password 401, token auth works."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_login_default_creds(client: TestClient) -> None:
    r = client.post(
        "/admin/api/login",
        json={"username": "admin", "password": "admin123"},
    )
    assert r.status_code == 200
    body = r.json()
    assert "token" in body
    assert body["expires_in"] > 0


def test_login_wrong_password_401(client: TestClient) -> None:
    r = client.post(
        "/admin/api/login",
        json={"username": "admin", "password": "wrong"},
    )
    assert r.status_code == 401


def test_protected_endpoint_requires_token(client: TestClient) -> None:
    r = client.get("/admin/api/config")
    assert r.status_code == 401


def test_invalid_token_rejected(client: TestClient) -> None:
    r = client.get(
        "/admin/api/config",
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert r.status_code == 401


def test_valid_token_passes(client: TestClient, admin_headers: dict) -> None:
    r = client.get("/admin/api/config", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert "upstream_keys" in body
    assert "proxy_keys" in body
    assert "admin" in body
