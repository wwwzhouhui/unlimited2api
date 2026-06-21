"""Per-request context shared between route dependencies and the logging middleware.

These ContextVars let ``authenticate_client`` and ``get_upstream_key`` stash
identifiers they discover during request handling so the ASGI logging wrapper
(see ``logging_middleware.py``) can write them into ``request_logs`` after
the response completes.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class RequestLogContext:
    proxy_key_id: int | None = None
    proxy_key_label: str | None = None
    upstream_key_id: int | None = None
    upstream_key_label: str | None = None
    upstream_retries: int = 0
    model: str | None = None
    stream: bool = False
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    extra: dict = field(default_factory=dict)


current: ContextVar[RequestLogContext] = ContextVar(
    "unlimited2api_request_log_context", default=RequestLogContext()
)


def reset() -> RequestLogContext:
    ctx = RequestLogContext()
    current.set(ctx)
    return ctx


def get() -> RequestLogContext:
    return current.get()
