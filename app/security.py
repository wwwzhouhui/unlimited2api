"""Password hashing and admin-token issue/verify.

We avoid pulling in extra deps (passlib / pyjwt) — pbkdf2 + hmac from the
stdlib cover everything we need. Tokens are HS256-style HMAC over a small
JSON payload ``{exp, jti}``. Valid jti are tracked in-memory; restart
invalidates outstanding tokens, which is acceptable for an admin panel.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from threading import Lock

from app.config import get_settings

_PBKDF2_ITERATIONS = 200_000
_SALT_BYTES = 16
_TOKEN_LIFETIME_DEFAULT = 3600

_active_jtis: set[str] = set()
_active_jtis_lock = Lock()


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = os.urandom(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, iters, salt_b64, digest_b64 = encoded.split("$")
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iters)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


# ---------------------------------------------------------------------------
# Admin tokens
# ---------------------------------------------------------------------------

def _secret_bytes() -> bytes:
    return get_settings().secret_key.encode("utf-8")


def _ttl() -> int:
    return int(get_settings().admin_token_ttl_seconds or _TOKEN_LIFETIME_DEFAULT)


def _sign(payload_b64: str) -> str:
    return hmac.new(_secret_bytes(), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()


def issue_admin_token(*, ttl: int | None = None) -> tuple[str, int]:
    lifetime = ttl if ttl is not None else _ttl()
    jti = secrets.token_urlsafe(16)
    exp = int(time.time()) + lifetime
    payload = {"exp": exp, "jti": jti}
    payload_json = json.dumps(payload, separators=(",", ":"))
    payload_b64 = base64.urlsafe_b64encode(payload_json.encode("utf-8")).decode("ascii").rstrip("=")
    sig = _sign(payload_b64)
    token = f"{payload_b64}.{sig}"
    with _active_jtis_lock:
        _active_jtis.add(jti)
    return token, lifetime


def verify_admin_token(token: str) -> bool:
    if not token or "." not in token:
        return False
    payload_b64, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(_sign(payload_b64), sig):
        return False
    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        payload = json.loads(decoded)
    except (ValueError, json.JSONDecodeError):
        return False
    if int(payload.get("exp", 0)) < int(time.time()):
        return False
    jti = payload.get("jti")
    with _active_jtis_lock:
        return jti in _active_jtis


def revoke_admin_token(token: str) -> None:
    if not token or "." not in token:
        return
    payload_b64, _ = token.rsplit(".", 1)
    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        payload = json.loads(decoded)
    except (ValueError, json.JSONDecodeError):
        return
    jti = payload.get("jti")
    with _active_jtis_lock:
        _active_jtis.discard(jti)
