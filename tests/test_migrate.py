"""migrate_from_env seeds upstream/proxy keys and the default admin once."""

from __future__ import annotations

from app.config import Settings
from app.store import AdminStore, ProxyKeys, SettingsStore, UpstreamKeys, migrate_from_env


def test_migrate_seeds_from_env(data_dir) -> None:
    settings = Settings(
        _env_file=None,
        unlimited_surf_api_key="ua_test_upstream",
        worker_api_key="sk_worker_xyz",
    )
    migrate_from_env(settings)

    upstream = UpstreamKeys.list()
    proxy = ProxyKeys.list()
    admin = AdminStore.get()

    assert len(upstream) == 1
    assert upstream[0].key_value == "ua_test_upstream"
    assert len(proxy) == 1
    assert proxy[0].key_value == "sk_worker_xyz"
    assert admin is not None
    assert admin.username == "admin"
    assert admin.password_is_default is True


def test_migrate_is_idempotent(data_dir) -> None:
    settings = Settings(_env_file=None, unlimited_surf_api_key="ua_x", worker_api_key="sk_y")
    migrate_from_env(settings)
    # Second call should NOT add duplicate rows.
    migrate_from_env(settings)
    assert len(UpstreamKeys.list()) == 1
    assert len(ProxyKeys.list()) == 1
    assert SettingsStore.get("_migrated_from_env") == "1"


def test_migrate_without_env_keys_still_creates_admin(data_dir) -> None:
    settings = Settings(_env_file=None)
    migrate_from_env(settings)
    assert AdminStore.get() is not None
    assert UpstreamKeys.list() == []
    assert ProxyKeys.list() == []
