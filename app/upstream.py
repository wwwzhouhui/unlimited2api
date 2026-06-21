"""HTTP layer for talking to the unlimited.surf upstream.

The upstream ``/api/chat`` endpoint always answers with an SSE stream, so the
chat path uses streaming requests internally even for non-streaming clients:
``collect_chat`` consumes the whole stream to assemble plain text, while
``stream_chat_response`` pipes the stream through a transformer that rewrites
the upstream events into the client's expected SSE format.

Multiple upstream keys
----------------------
All chat/JSON/file calls go through ``with_retry`` which:
1. acquires a key from ``key_rotation`` (round-robin, skipping cooled-down keys)
2. runs the caller's coroutine
3. on 429/5xx or transport error → ``report_failure`` and retry the next key
4. on success → ``report_success``

Streaming responses can only retry during connection establishment — once the
first byte is on the wire the SSE contract can't be replayed.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

import httpx
from fastapi import HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from app import key_rotation
from app.config import Settings
from app.request_context import get as get_log_ctx
from app.store import UpstreamKeys

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "host",
    "content-length",
}

StreamTransformer = Callable[[AsyncIterator[bytes]], AsyncIterator[bytes]]

T = TypeVar("T")


class RetryableUpstreamError(Exception):
    """Signals the retry loop to try the next key."""

    def __init__(self, status_code: int | None, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def upstream_url(settings: Settings, path: str) -> str:
    return f"{settings.upstream_base_url.rstrip('/')}/{path.lstrip('/')}"


def upstream_headers(token: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "text/event-stream, application/json;q=0.5, */*;q=0.1",
    }
    if extra:
        headers.update(extra)
    return headers


def filtered_response_headers(headers: httpx.Headers) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() not in HOP_BY_HOP_HEADERS}


async def with_retry(
    settings: Settings,
    fn: Callable[[str], Awaitable[T]],
    *,
    max_attempts: int = 3,
) -> tuple[T, int]:
    """Run ``fn(upstream_token)`` with round-robin retry on retryable errors.

    Returns ``(result, attempts_used)``. Stamps upstream_key_id / upstream_retries
    into the request-log context so the middleware records what really happened.
    """
    last_error: Exception | None = None
    attempts = 0
    ctx = get_log_ctx()
    while attempts < max_attempts:
        acquisition = await key_rotation.acquire_upstream_key()
        ctx.upstream_key_id = acquisition.key_id
        ctx.upstream_key_label = acquisition.label
        attempts += 1
        ctx.upstream_retries = attempts - 1
        try:
            result = await fn(acquisition.key_value)
        except RetryableUpstreamError as exc:
            key_rotation.report_failure(
                acquisition.key_id, status_code=exc.status_code, error=exc.message
            )
            last_error = exc
            continue
        except HTTPException as exc:
            status_code = exc.status_code
            if status_code in key_rotation.RETRYABLE_STATUSES or status_code >= 500:
                key_rotation.report_failure(
                    acquisition.key_id,
                    status_code=status_code,
                    error=str(exc.detail),
                )
                last_error = exc
                continue
            # 4xx: log the failure (visible in admin UI) but don't cooldown.
            key_rotation.report_failure(
                acquisition.key_id,
                status_code=status_code,
                error=str(exc.detail),
            )
            raise
        except (httpx.TransportError, httpx.RemoteProtocolError) as exc:
            key_rotation.report_failure(
                acquisition.key_id, status_code=None, error=str(exc)
            )
            last_error = exc
            continue
        key_rotation.report_success(acquisition.key_id)
        return result, attempts
    detail = str(last_error) if last_error else "All upstream keys failed"
    raise HTTPException(status_code=502, detail=f"Upstream exhausted: {detail}")


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------

async def _get_json_with_token(settings: Settings, token: str, path: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        resp = await client.get(
            upstream_url(settings, path), headers=upstream_headers(token)
        )
        if resp.status_code in key_rotation.RETRYABLE_STATUSES:
            raise RetryableUpstreamError(resp.status_code, f"GET {path} -> {resp.status_code}")
        return resp


async def get_json(settings: Settings, _unused_token: str, path: str) -> httpx.Response:
    response, _ = await with_retry(
        settings, lambda token: _get_json_with_token(settings, token, path)
    )
    return response


async def _post_json_with_token(
    settings: Settings, token: str, path: str, payload: dict[str, Any]
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        resp = await client.post(
            upstream_url(settings, path),
            headers=upstream_headers(token, {"Content-Type": "application/json"}),
            json=payload,
        )
        if resp.status_code in key_rotation.RETRYABLE_STATUSES:
            raise RetryableUpstreamError(resp.status_code, f"POST {path} -> {resp.status_code}")
        return resp


async def post_json(
    settings: Settings, _unused_token: str, path: str, payload: dict[str, Any]
) -> httpx.Response:
    response, _ = await with_retry(
        settings, lambda token: _post_json_with_token(settings, token, path, payload)
    )
    return response


# ---------------------------------------------------------------------------
# Chat (SSE-based) helpers
# ---------------------------------------------------------------------------

async def _open_upstream_stream_for_token(
    settings: Settings, token: str, payload: dict[str, Any]
) -> tuple[httpx.AsyncClient, httpx.Response]:
    """Open a streaming POST to /api/chat using the provided token.

    Raises ``RetryableUpstreamError`` for 429/5xx so the retry loop can pick
    another key; raises ``HTTPException`` for other 4xx so the request fails
    fast. Caller MUST close both response and client.
    """
    client = httpx.AsyncClient(timeout=None)
    request = client.build_request(
        "POST",
        upstream_url(settings, "/api/chat"),
        headers=upstream_headers(token, {"Content-Type": "application/json"}),
        json=payload,
    )
    response = await client.send(request, stream=True)
    if response.status_code in key_rotation.RETRYABLE_STATUSES:
        try:
            await response.aread()
            detail: Any = response.text
        except ValueError:
            detail = "unreadable upstream response"
        await response.aclose()
        await client.aclose()
        raise RetryableUpstreamError(
            response.status_code, f"POST /api/chat -> {response.status_code}: {detail}"
        )
    if response.status_code >= 400:
        try:
            await response.aread()
            detail = response.json()
        except ValueError:
            detail = response.text
        await response.aclose()
        await client.aclose()
        raise HTTPException(status_code=response.status_code, detail=detail)
    return client, response


async def collect_chat(settings: Settings, _unused_token: str, payload: dict[str, Any]) -> dict[str, Any]:
    """POST to /api/chat and aggregate the SSE response into plain text."""
    from app.compat import collect_upstream_result

    async def run(token: str) -> dict[str, Any]:
        client, response = await _open_upstream_stream_for_token(settings, token, payload)
        try:
            return await collect_upstream_result(response.aiter_bytes())
        finally:
            await response.aclose()
            await client.aclose()

    result, _ = await with_retry(settings, run)

    # Surface upstream-embedded SSE errors (e.g. "Request failed with status
    # code 429") to the client as 502 instead of returning an empty 200.
    upstream_error = result.get("error")
    if upstream_error:
        status_code = 429 if "429" in upstream_error else 502
        raise HTTPException(
            status_code=status_code,
            detail=f"Upstream error: {upstream_error}",
        )
    return result


async def stream_chat_response(
    settings: Settings,
    _unused_token: str,
    payload: dict[str, Any],
    transformer: StreamTransformer,
) -> StreamingResponse:
    """POST to /api/chat and stream the upstream SSE through ``transformer``.

    Retry only happens during connection establishment. Once bytes flow, an
    upstream mid-stream error is reported but not retried (SSE cannot replay).
    """
    ctx = get_log_ctx()
    acquisition = await key_rotation.acquire_upstream_key()
    ctx.upstream_key_id = acquisition.key_id
    ctx.upstream_key_label = acquisition.label
    ctx.upstream_retries = 0

    attempts = 1
    last_error: Exception | None = None
    client: httpx.AsyncClient | None = None
    response: httpx.Response | None = None

    while True:
        try:
            client, response = await _open_upstream_stream_for_token(
                settings, acquisition.key_value, payload
            )
            break
        except RetryableUpstreamError as exc:
            key_rotation.report_failure(
                acquisition.key_id, status_code=exc.status_code, error=exc.message
            )
            last_error = exc
        except HTTPException as exc:
            status_code = exc.status_code
            if status_code in key_rotation.RETRYABLE_STATUSES or status_code >= 500:
                key_rotation.report_failure(
                    acquisition.key_id, status_code=status_code, error=str(exc.detail)
                )
                last_error = exc
            else:
                key_rotation.report_failure(
                    acquisition.key_id, status_code=status_code, error=str(exc.detail)
                )
                raise
        if attempts >= 3:
            detail = str(last_error) if last_error else "All upstream keys failed during connect"
            raise HTTPException(status_code=502, detail=f"Upstream exhausted: {detail}")
        attempts += 1
        ctx.upstream_retries = attempts - 1
        acquisition = await key_rotation.acquire_upstream_key()
        ctx.upstream_key_id = acquisition.key_id
        ctx.upstream_key_label = acquisition.label

    key_rotation.report_success(acquisition.key_id)
    chosen_label = acquisition.label
    chosen_id = acquisition.key_id

    async def iterator() -> AsyncIterator[bytes]:
        try:
            assert response is not None
            async for chunk in transformer(response.aiter_bytes()):
                if chunk:
                    yield chunk
        except Exception as exc:  # mid-stream upstream error
            key_rotation.report_failure(chosen_id, status_code=None, error=f"stream: {exc}")
            raise
        finally:
            if response is not None:
                await response.aclose()
            if client is not None:
                await client.aclose()

    return StreamingResponse(
        iterator(),
        status_code=200,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def proxy_raw_request(
    request: Request,
    settings: Settings,
    token: str,
    path: str,
) -> Response | StreamingResponse:
    """Pass-through for ``/api/*`` routes. Uses the provided token (no retry)."""
    url = upstream_url(settings, path)
    if request.url.query:
        url = f"{url}?{request.url.query}"

    headers = {
        k: v
        for k, v in request.headers.items()
        if k.lower() not in HOP_BY_HOP_HEADERS and k.lower() != "authorization"
    }
    headers["Authorization"] = f"Bearer {token}"

    body = await request.body()
    client = httpx.AsyncClient(timeout=None)
    upstream_request = client.build_request(request.method, url, headers=headers, content=body)
    response = await client.send(upstream_request, stream=True)

    content_type = response.headers.get("content-type", "")

    if "text/event-stream" in content_type:
        async def iterator() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_bytes():
                    if chunk:
                        yield chunk
            finally:
                await response.aclose()
                await client.aclose()

        return StreamingResponse(
            iterator(),
            status_code=response.status_code,
            media_type=content_type,
            headers=filtered_response_headers(response.headers),
        )

    content = await response.aread()
    await response.aclose()
    await client.aclose()
    return Response(
        content=content,
        status_code=response.status_code,
        media_type=content_type or None,
        headers=filtered_response_headers(response.headers),
    )


async def upload_file_to_extract(
    settings: Settings, _unused_token: str, file: UploadFile
) -> httpx.Response:
    async def run(token: str) -> httpx.Response:
        content = await file.read()
        files = {"file": (file.filename, content, file.content_type or "application/octet-stream")}
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            resp = await client.post(
                upstream_url(settings, "/api/attachments/extract"),
                headers=upstream_headers(token),
                files=files,
            )
            if resp.status_code in key_rotation.RETRYABLE_STATUSES:
                raise RetryableUpstreamError(
                    resp.status_code, f"POST /api/attachments/extract -> {resp.status_code}"
                )
            return resp

    response, _ = await with_retry(settings, run)
    return response


def raise_for_upstream_error(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    try:
        detail = response.json()
    except ValueError:
        detail = response.text
    raise HTTPException(status_code=response.status_code, detail=detail)
