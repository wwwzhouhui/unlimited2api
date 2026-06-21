"""Shared fixtures: point the SQLite store at a tmp dir and expose a TestClient."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings, reset_settings_cache


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Per-test DATA_DIR so SQLite state never leaks between tests.

    We override ``get_settings`` to read from a clean env (no .env file)
    so that ``migrate_from_env`` doesn't seed real keys.
    """
    target = tmp_path / "data"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(target))
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    reset_settings_cache()
    # Patch get_settings to avoid reading the real .env file.
    # pydantic-settings reads .env when Settings() is constructed;
    # by clearing the cached value and injecting env vars above,
    # the next call picks up only what we set.
    # However, .env on disk still wins over env vars for pydantic-settings.
    # So we also clear the two key env vars to ensure they're not set.
    monkeypatch.delenv("UNLIMITED_SURF_API_KEY", raising=False)
    monkeypatch.delenv("WORKER_API_KEY", raising=False)

    # Force a fresh Settings that ignores the on-disk .env file.
    test_settings = Settings(_env_file=None)
    import app.config as config_module
    monkeypatch.setattr(config_module, "get_settings", lambda: test_settings)

    # Reload db module with the new DATA_DIR.
    from app import db as db_module
    db_module.close_conn()
    db_module.init_db()
    yield target
    db_module.close_conn()


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_token(client: TestClient) -> str:
    r = client.post(
        "/admin/api/login",
        json={"username": "admin", "password": "admin123"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


@pytest.fixture
def admin_headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}
