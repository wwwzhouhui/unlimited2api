"""ASGI middleware that records request metadata into ``request_logs``.

Implementation notes
-------------------
We deliberately do NOT inherit from ``BaseHTTPMiddleware``: it buffers the
response body, which breaks SSE streaming. Instead we wrap the ASGI app
directly and intercept ``http.response.start`` / ``http.response.body``
messages. For streaming responses we capture the status code from the
``http.response.start`` message and don't try to parse the body.

Token usage is parsed opportunistically for small JSON responses (under
64 KiB) where the compat layer has already injected a ``usage`` block.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from app.request_context import get as get_log_ctx, reset as reset_log_ctx
from app.store import RequestLogStore

_MAX_BODY_FOR_USAGE = 64 * 1024
_BODY_BUFFER_LIMIT = 64 * 1024  # don't buffer more than this even for usage parsing

_SKIP_PATH_PREFIXES = ("/admin", "/v1/setup", "/v1/codex", "/v1/mcp")
_SKIP_PATHS_EXACT = {"/health"}


def _should_skip(path: str) -> bool:
    if path in _SKIP_PATHS_EXACT:
        return True
    return any(path.startswith(p) for p in _SKIP_PATH_PREFIXES)


def _maybe_parse_usage(body: bytes, content_type: str) -> dict[str, int | None]:
    """Best-effort extraction of token counts from a JSON response body."""
    if "application/json" not in content_type or not body:
        return {}
    if len(body) > _MAX_BODY_FOR_USAGE:
        return {}
    try:
        data = json.loads(body)
    except (ValueError, json.JSONDecodeError):
        return {}
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return {}
    return {
        "prompt_tokens": _as_int(usage.get("prompt_tokens")),
        "completion_tokens": _as_int(usage.get("completion_tokens")),
        "total_tokens": _as_int(usage.get("total_tokens")),
    }


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def make_logging_middleware(app: Callable) -> Callable:
    """Wrap an ASGI app with request-log recording."""

    async def wrapped(scope, receive, send):
        if scope.get("type") != "http":
            await app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if _should_skip(path):
            await app(scope, receive, send)
            return

        reset_log_ctx()
        ctx = get_log_ctx()

        method: str = scope.get("method", "GET")
        client = scope.get("client") or (None, None)
        client_ip = client[0] if client else None
        started = time.time()

        status_holder: dict[str, Any] = {"code": None, "ct": "", "stream": False}
        body_chunks: list[bytes] = []
        state = {"buffering": True}

        async def send_wrapper(message):
            mtype = message.get("type")
            if mtype == "http.response.start":
                status_holder["code"] = int(message.get("status", 0))
                headers = message.get("headers") or []
                for raw_k, raw_v in headers:
                    key = raw_k.decode("latin-1") if isinstance(raw_k, bytes) else raw_k
                    if key.lower() == "content-type":
                        val = raw_v.decode("latin-1") if isinstance(raw_v, bytes) else raw_v
                        status_holder["ct"] = val
                        if "text/event-stream" in val:
                            status_holder["stream"] = True
                            state["buffering"] = False
                        break
            elif mtype == "http.response.body" and state["buffering"]:
                chunk = message.get("body", b"") or b""
                if sum(len(c) for c in body_chunks) + len(chunk) <= _BODY_BUFFER_LIMIT:
                    body_chunks.append(chunk)
                if not message.get("more_body"):
                    state["buffering"] = False
            await send(message)

        error_text: str | None = None
        try:
            await app(scope, receive, send_wrapper)
        except Exception as exc:  # noqa: BLE001 — we want to log every failure
            error_text = f"{type(exc).__name__}: {exc}"
            if status_holder["code"] is None:
                status_holder["code"] = 500
            raise
        finally:
            try:
                duration_ms = int((time.time() - started) * 1000)
                status_code = status_holder["code"] or (500 if error_text else 200)
                body_bytes = b"".join(body_chunks) if body_chunks else b""
                usage = (
                    _maybe_parse_usage(body_bytes, status_holder["ct"])
                    if body_bytes
                    else {}
                )
                RequestLogStore.insert(
                    ts=started,
                    client_ip=client_ip,
                    proxy_key_id=ctx.proxy_key_id,
                    proxy_key_label=ctx.proxy_key_label,
                    upstream_key_id=ctx.upstream_key_id,
                    upstream_key_label=ctx.upstream_key_label,
                    endpoint=path,
                    method=method,
                    model=ctx.model,
                    status_code=status_code,
                    duration_ms=duration_ms,
                    prompt_tokens=usage.get("prompt_tokens") or ctx.prompt_tokens,
                    completion_tokens=usage.get("completion_tokens") or ctx.completion_tokens,
                    total_tokens=usage.get("total_tokens") or ctx.total_tokens,
                    stream=status_holder["stream"] or ctx.stream,
                    upstream_retries=ctx.upstream_retries,
                    error=error_text,
                )
            except Exception:
                # Logging must never break the request path.
                pass

    return wrapped
