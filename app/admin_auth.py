"""Admin authentication dependency.

Every ``/admin/api/*`` route (except ``/login`` and the local ``/health``)
depends on ``require_admin`` which validates the bearer token via
``app.security.verify_admin_token``.
"""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status

from app.security import verify_admin_token


async def require_admin(authorization: str | None = Header(default=None)) -> None:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing admin token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin auth scheme",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not verify_admin_token(token.strip()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin token invalid or expired",
            headers={"WWW-Authenticate": "Bearer"},
        )


AdminDep = Depends(require_admin)
