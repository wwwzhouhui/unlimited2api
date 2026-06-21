import pytest
from fastapi import HTTPException

from app.auth import extract_bearer_token, resolve_upstream_token
from app.config import Settings


def test_extract_bearer_token() -> None:
    assert extract_bearer_token("Bearer abc") == "abc"
    assert extract_bearer_token("bearer abc") == "abc"
    assert extract_bearer_token("Basic abc") is None
    assert extract_bearer_token(None) is None


def test_worker_key_requires_match() -> None:
    settings = Settings(_env_file=None, worker_api_key="client", unlimited_surf_api_key="upstream")
    assert resolve_upstream_token("Bearer client", settings) == "upstream"
    with pytest.raises(HTTPException):
        resolve_upstream_token("Bearer wrong", settings)


def test_compat_mode_uses_inbound_or_configured_key() -> None:
    assert resolve_upstream_token("Bearer inbound", Settings(_env_file=None)) == "inbound"
    assert resolve_upstream_token(None, Settings(_env_file=None, unlimited_surf_api_key="configured")) == "configured"
