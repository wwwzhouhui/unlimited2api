"""Admin REST API.

All endpoints live under ``/admin/api``. ``/login`` and ``/health`` are
public; everything else requires ``require_admin``.
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.admin_auth import require_admin
from app.config import Settings, get_settings
from app.security import (
    hash_password,
    issue_admin_token,
    revoke_admin_token,
    verify_admin_token,
    verify_password,
)
from app.store import (
    AdminStore,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
    ProxyKeys,
    RequestLogStore,
    SettingsStore,
    UpstreamKeys,
    endpoints_summary,
    mask_key,
)
import httpx

router = APIRouter(prefix="/admin/api", tags=["admin"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChange(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8)


class UpstreamKeyCreate(BaseModel):
    key_value: str = Field(min_length=1)
    label: str | None = None


class UpstreamKeyPatch(BaseModel):
    enabled: bool | None = None
    label: str | None = None
    reset_cooldown: bool | None = None


class ProxyKeyCreate(BaseModel):
    key_value: str | None = None
    label: str | None = None


class ProxyKeyPatch(BaseModel):
    enabled: bool | None = None
    label: str | None = None


class SettingsUpdate(BaseModel):
    proxy_auth_enabled: bool | None = None
    log_retention_days: int | None = None
    default_upstream_label: str | None = None


# ---------------------------------------------------------------------------
# Login / logout
# ---------------------------------------------------------------------------

@router.post("/login")
async def login(payload: LoginRequest):
    admin = AdminStore.get()
    if admin is None:
        # Bootstrapping — create the default admin if the table is empty.
        admin = AdminStore.upsert(
            username=DEFAULT_ADMIN_USERNAME,
            password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
            password_is_default=True,
        )
    if payload.username != admin.username or not verify_password(
        payload.password, admin.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码不正确",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, ttl = issue_admin_token()
    return {"token": token, "expires_in": ttl}


@router.post("/logout", dependencies=[Depends(require_admin)])
async def logout(authorization: str | None = None) -> dict[str, bool]:
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token:
            revoke_admin_token(token.strip())
    return {"ok": True}


# ---------------------------------------------------------------------------
# Health (admin-flavored)
# ---------------------------------------------------------------------------

@router.get("/health", dependencies=[Depends(require_admin)])
async def admin_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "unlimited2api",
        "upstream_keys": len(UpstreamKeys.list()),
        "proxy_keys": len(ProxyKeys.list()),
        "admin_username": (AdminStore.get().username if AdminStore.get() else None),
    }


# ---------------------------------------------------------------------------
# Config (masked overview)
# ---------------------------------------------------------------------------

def _serialize_config(settings: Settings) -> dict[str, Any]:
    upstream = UpstreamKeys.list()
    proxy = ProxyKeys.list()
    admin = AdminStore.get()
    snap = SettingsStore.snapshot()
    return {
        "settings": {
            "upstream_base_url": settings.upstream_base_url,
            "proxy_auth_enabled": snap.get("proxy_auth_enabled", "1") == "1",
            "log_retention_days": int(snap.get("log_retention_days", "30")),
            "default_upstream_label": snap.get("default_upstream_label", ""),
            "request_timeout_seconds": settings.request_timeout_seconds,
            "cors_origins": settings.cors_origins,
        },
        "upstream_keys": {
            "count": len(upstream),
            "items": [
                {
                    "id": k.id,
                    "label": k.label,
                    "enabled": k.enabled,
                    "masked": mask_key(k.key_value),
                    "fail_count": k.fail_count,
                    "cooldown_until": k.cooldown_until or None,
                    "last_used_at": k.last_used_at,
                    "last_error": k.last_error,
                    "created_at": k.created_at,
                }
                for k in upstream
            ],
        },
        "proxy_keys": {
            "count": len(proxy),
            "items": [
                {
                    "id": k.id,
                    "label": k.label,
                    "enabled": k.enabled,
                    "key_value": k.key_value,
                    "masked": mask_key(k.key_value),
                    "created_at": k.created_at,
                    "last_used_at": k.last_used_at,
                }
                for k in proxy
            ],
        },
        "admin": {
            "username": admin.username if admin else None,
            "using_default_password": bool(admin.password_is_default) if admin else True,
        },
        "service": {
            "data_dir": settings.data_dir,
        },
    }


@router.get("/config", dependencies=[Depends(require_admin)])
async def get_config(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    return _serialize_config(settings)


# ---------------------------------------------------------------------------
# Upstream keys
# ---------------------------------------------------------------------------

@router.get("/upstream-keys", dependencies=[Depends(require_admin)])
async def list_upstream_keys() -> dict[str, Any]:
    return {
        "items": [
            {
                "id": k.id,
                "label": k.label,
                "enabled": k.enabled,
                "masked": mask_key(k.key_value),
                "fail_count": k.fail_count,
                "cooldown_until": k.cooldown_until or None,
                "last_used_at": k.last_used_at,
                "last_error": k.last_error,
                "created_at": k.created_at,
            }
            for k in UpstreamKeys.list()
        ]
    }


@router.post("/upstream-keys", dependencies=[Depends(require_admin)])
async def create_upstream_key(
    payload: UpstreamKeyCreate,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        UpstreamKeys.add(payload.key_value.strip(), payload.label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _serialize_config(settings)


@router.patch("/upstream-keys/{key_id}", dependencies=[Depends(require_admin)])
async def patch_upstream_key(
    key_id: int,
    payload: UpstreamKeyPatch,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    existing = UpstreamKeys.get(key_id)
    if not existing:
        raise HTTPException(status_code=404, detail="上游 Key 不存在")
    UpstreamKeys.update(
        key_id,
        enabled=payload.enabled,
        label=payload.label,
        reset_cooldown=bool(payload.reset_cooldown),
    )
    return _serialize_config(settings)


@router.delete("/upstream-keys/{key_id}", dependencies=[Depends(require_admin)])
async def delete_upstream_key(
    key_id: int,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not UpstreamKeys.delete(key_id):
        raise HTTPException(status_code=404, detail="上游 Key 不存在")
    return _serialize_config(settings)


@router.post("/upstream-keys/{key_id}/test", dependencies=[Depends(require_admin)])
async def test_upstream_key(
    key_id: int,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    key = UpstreamKeys.get(key_id)
    if not key:
        raise HTTPException(status_code=404, detail="上游 Key 不存在")
    try:
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            resp = await client.get(
                f"{settings.upstream_base_url.rstrip('/')}/api/models",
                headers={
                    "Authorization": f"Bearer {key.key_value}",
                    "Accept": "application/json",
                },
            )
        ok = resp.status_code < 400
        return {
            "ok": ok,
            "status_code": resp.status_code,
            "detail": "上游响应正常" if ok else f"上游返回 {resp.status_code}",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status_code": 0, "detail": f"请求失败：{exc}"}


# ---------------------------------------------------------------------------
# Proxy keys
# ---------------------------------------------------------------------------

@router.get("/proxy-keys", dependencies=[Depends(require_admin)])
async def list_proxy_keys() -> dict[str, Any]:
    return {
        "items": [
            {
                "id": k.id,
                "label": k.label,
                "enabled": k.enabled,
                "key_value": k.key_value,
                "masked": mask_key(k.key_value),
                "created_at": k.created_at,
                "last_used_at": k.last_used_at,
            }
            for k in ProxyKeys.list()
        ]
    }


def _generate_proxy_key_value() -> str:
    return f"sk-u2a-{secrets.token_urlsafe(32)}"


@router.post("/proxy-keys", dependencies=[Depends(require_admin)])
async def create_proxy_key(
    payload: ProxyKeyCreate,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    key_value = (payload.key_value or "").strip() or _generate_proxy_key_value()
    try:
        ProxyKeys.add(key_value, payload.label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return _serialize_config(settings)


@router.post("/proxy-keys/generate", dependencies=[Depends(require_admin)])
async def generate_proxy_key(settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    key_value = _generate_proxy_key_value()
    ProxyKeys.add(key_value)
    return {"key": key_value, **_serialize_config(settings)}


@router.patch("/proxy-keys/{key_id}", dependencies=[Depends(require_admin)])
async def patch_proxy_key(
    key_id: int,
    payload: ProxyKeyPatch,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not ProxyKeys.get(key_id):
        raise HTTPException(status_code=404, detail="代理 Key 不存在")
    ProxyKeys.update(key_id, enabled=payload.enabled, label=payload.label)
    return _serialize_config(settings)


@router.delete("/proxy-keys/{key_id}", dependencies=[Depends(require_admin)])
async def delete_proxy_key(
    key_id: int,
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not ProxyKeys.delete(key_id):
        raise HTTPException(status_code=404, detail="代理 Key 不存在")
    return _serialize_config(settings)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@router.get("/settings", dependencies=[Depends(require_admin)])
async def get_settings_endpoint() -> dict[str, Any]:
    snap = SettingsStore.snapshot()
    return {
        "proxy_auth_enabled": snap.get("proxy_auth_enabled", "1") == "1",
        "log_retention_days": int(snap.get("log_retention_days", "30")),
        "default_upstream_label": snap.get("default_upstream_label", ""),
    }


@router.put("/settings", dependencies=[Depends(require_admin)])
async def update_settings_endpoint(payload: SettingsUpdate) -> dict[str, Any]:
    if payload.proxy_auth_enabled is not None:
        SettingsStore.set("proxy_auth_enabled", "1" if payload.proxy_auth_enabled else "0")
    if payload.log_retention_days is not None:
        if payload.log_retention_days < 1:
            raise HTTPException(status_code=400, detail="日志保留天数必须大于 0")
        SettingsStore.set("log_retention_days", str(payload.log_retention_days))
    if payload.default_upstream_label is not None:
        SettingsStore.set("default_upstream_label", payload.default_upstream_label.strip())
    return await get_settings_endpoint()


# ---------------------------------------------------------------------------
# Password
# ---------------------------------------------------------------------------

@router.put("/password", dependencies=[Depends(require_admin)])
async def change_password(payload: PasswordChange) -> dict[str, Any]:
    admin = AdminStore.get()
    if admin is None:
        raise HTTPException(status_code=500, detail="管理员账号未初始化")
    if not verify_password(payload.old_password, admin.password_hash):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    AdminStore.upsert(
        password_hash=hash_password(payload.new_password),
        password_is_default=False,
    )
    return {"message": "密码已修改"}


# ---------------------------------------------------------------------------
# Logs / stats
# ---------------------------------------------------------------------------

@router.get("/logs", dependencies=[Depends(require_admin)])
async def list_logs(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    endpoint: str | None = None,
    status: str | None = None,
    since: float | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    items, total = RequestLogStore.list(
        limit=limit,
        offset=offset,
        endpoint=endpoint,
        status=status,
        since=since,
        q=q,
    )
    return {
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
        "endpoints": endpoints_summary(),
    }


@router.get("/stats", dependencies=[Depends(require_admin)])
async def get_stats() -> dict[str, Any]:
    return RequestLogStore.stats()


@router.post("/logs/prune", dependencies=[Depends(require_admin)])
async def prune_logs() -> dict[str, Any]:
    removed = RequestLogStore.prune(SettingsStore.log_retention_days())
    return {"removed": removed}
