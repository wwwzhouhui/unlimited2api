"""Client authentication and upstream-key acquisition.

Two FastAPI dependencies replace the old ``resolve_upstream_token``:

* ``authenticate_client`` validates the inbound bearer token against the
  ``proxy_keys`` table (or accepts anything when proxy auth is disabled and
  no proxy keys exist — keeps the dev/single-user workflow working).
* ``get_upstream_key`` pulls the next upstream key via the rotation module
  and stamps its id into the request-log context.
"""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings, get_settings
from app import key_rotation
from app.request_context import get as get_log_ctx
from app.store import ProxyKeys, SettingsStore


def extract_bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


async def authenticate_client(
    request: Request,
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> ProxyKey | None:
    """Validate the inbound token against the proxy_keys table.

    Behaviour matrix:
    * ``proxy_auth_enabled=true``: inbound token MUST match an enabled proxy
      key. 401 otherwise.
    * ``proxy_auth_enabled=false``: accept any token (including none). The
      request still gets logged but without a proxy_key_id.
    """
    inbound = extract_bearer_token(authorization)
    ctx = get_log_ctx()

    if SettingsStore.proxy_auth_enabled():
        existing = ProxyKeys.list()
        if not existing:
            # No proxy keys configured yet — refuse rather than silently allow.
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="No proxy API key configured. Log in to the admin UI to create one.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not inbound:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        pk = ProxyKeys.find_active(inbound)
        if pk is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        ctx.proxy_key_id = pk.id
        ctx.proxy_key_label = pk.label
        ProxyKeys.mark_used(pk.id)
        return pk

    # Proxy auth disabled — pass through.
    return None


async def get_upstream_key(
    settings: Settings = Depends(get_settings),
):
    """Pick the next upstream key and stamp its id into the log context."""
    acquisition = await key_rotation.acquire_upstream_key()
    ctx = get_log_ctx()
    ctx.upstream_key_id = acquisition.key_id
    ctx.upstream_key_label = acquisition.label
    return acquisition


# Backwards-compatible helper for code/tests that still wants a single string token.
# Deprecated; new code should depend on the two functions above.
def resolve_upstream_token(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> str:
    """Legacy resolver retained for tests. Returns the *first* upstream key value.

    New code MUST use ``authenticate_client`` + ``get_upstream_key`` instead.
    """
    inbound = extract_bearer_token(authorization)
    if settings.worker_api_key:
        if inbound != settings.worker_api_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not settings.unlimited_surf_api_key:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="UNLIMITED_SURF_API_KEY is required when WORKER_API_KEY is set",
            )
        return settings.unlimited_surf_api_key
    token = settings.unlimited_surf_api_key or inbound
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token
