from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.admin import router as admin_router
from app.auth import authenticate_client, get_upstream_key
from app.compat import (
    anthropic_message_stream_bytes,
    anthropic_messages_to_upstream,
    build_anthropic_message,
    build_openai_chat_completion,
    build_responses,
    normalize_model_list,
    openai_chat_stream_bytes,
    openai_chat_to_upstream,
    responses_stream_bytes,
    responses_to_upstream,
)
from app.config import Settings, get_settings
from app.db import init_db
from app.logging_middleware import make_logging_middleware
from app.request_context import get as get_log_ctx
from app.store import migrate_from_env
from app.upstream import (
    collect_chat,
    get_json,
    proxy_raw_request,
    raise_for_upstream_error,
    stream_chat_response,
    upload_file_to_extract,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    migrate_from_env(get_settings())
    yield


fastapi_app = FastAPI(title="unlimited2api", version="0.2.0", lifespan=lifespan)

_settings_for_middleware = get_settings()
fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings_for_middleware.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

fastapi_app.include_router(admin_router)


@fastapi_app.get("/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "service": "unlimited2api"}


@fastapi_app.api_route(
    "/api/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    response_model=None,
)
async def raw_api_proxy(
    path: str,
    request: Request,
    _client=Depends(authenticate_client),
    upstream=Depends(get_upstream_key),
    settings: Settings = Depends(get_settings),
) -> Response | StreamingResponse:
    return await proxy_raw_request(request, settings, upstream.key_value, f"/api/{path}")


@fastapi_app.get("/v1/models")
@fastapi_app.get("/anthropic/v1/models")
async def models(
    _client=Depends(authenticate_client),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    # get_json uses with_retry to acquire and rotate keys internally
    response = await get_json(settings, "", "/api/models")
    raise_for_upstream_error(response)
    return JSONResponse(normalize_model_list(response.json()))


@fastapi_app.post("/v1/chat/completions", response_model=None)
async def chat_completions(
    payload: dict[str, Any],
    _client=Depends(authenticate_client),
    settings: Settings = Depends(get_settings),
) -> Response | StreamingResponse:
    upstream_payload = openai_chat_to_upstream(payload)
    requested_model = payload.get("model")
    input_text = upstream_payload.get("message", "")
    get_log_ctx().model = requested_model
    if payload.get("stream"):
        get_log_ctx().stream = True
        return await stream_chat_response(
            settings,
            "",
            upstream_payload,
            lambda upstream: openai_chat_stream_bytes(upstream, requested_model),
        )
    result = await collect_chat(settings, "", upstream_payload)
    return JSONResponse(build_openai_chat_completion(result, requested_model, input_text))


@fastapi_app.post("/v1/responses", response_model=None)
async def responses(
    payload: dict[str, Any],
    _client=Depends(authenticate_client),
    settings: Settings = Depends(get_settings),
) -> Response | StreamingResponse:
    upstream_payload = responses_to_upstream(payload)
    requested_model = payload.get("model")
    input_text = upstream_payload.get("message", "")
    get_log_ctx().model = requested_model
    if payload.get("stream"):
        get_log_ctx().stream = True
        return await stream_chat_response(
            settings,
            "",
            upstream_payload,
            lambda upstream: responses_stream_bytes(upstream, requested_model),
        )
    result = await collect_chat(settings, "", upstream_payload)
    return JSONResponse(build_responses(result, requested_model, input_text))


@fastapi_app.post("/v1/messages", response_model=None)
@fastapi_app.post("/anthropic/v1/messages", response_model=None)
async def anthropic_messages(
    payload: dict[str, Any],
    _client=Depends(authenticate_client),
    settings: Settings = Depends(get_settings),
) -> Response | StreamingResponse:
    upstream_payload = anthropic_messages_to_upstream(payload)
    requested_model = payload.get("model")
    input_text = upstream_payload.get("message", "")
    get_log_ctx().model = requested_model
    if payload.get("stream"):
        get_log_ctx().stream = True
        return await stream_chat_response(
            settings,
            "",
            upstream_payload,
            lambda upstream: anthropic_message_stream_bytes(upstream, requested_model),
        )
    result = await collect_chat(settings, "", upstream_payload)
    return JSONResponse(build_anthropic_message(result, requested_model, input_text))


@fastapi_app.post("/v1/files")
async def files(
    file: UploadFile = File(...),
    _client=Depends(authenticate_client),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    response = await upload_file_to_extract(settings, "", file)
    raise_for_upstream_error(response)
    return JSONResponse(response.json())


@fastapi_app.get("/v1/setup")
async def setup() -> dict[str, Any]:
    return {
        "name": "unlimited2api",
        "base_url": "/v1",
        "openai": {
            "base_url": "http://127.0.0.1:8000/v1",
            "endpoints": ["/chat/completions", "/responses", "/models", "/files"],
        },
        "anthropic": {
            "base_url": "http://127.0.0.1:8000",
            "endpoints": ["/v1/messages", "/anthropic/v1/messages", "/anthropic/v1/models"],
        },
    }


@fastapi_app.get("/v1/codex")
async def codex() -> dict[str, Any]:
    return {
        "OPENAI_BASE_URL": "http://127.0.0.1:8000/v1",
        "OPENAI_API_KEY": "<your proxy key from the admin UI>",
    }


@fastapi_app.get("/v1/mcp")
async def mcp() -> dict[str, Any]:
    return {
        "note": "MCP servers run locally in your agent or IDE. This service only exposes model API endpoints.",
        "base_url": "http://127.0.0.1:8000/v1",
    }


# ---------------------------------------------------------------------------
# Static admin UI — serve built React assets from ../admin-static
# ---------------------------------------------------------------------------

ADMIN_STATIC_DIR = Path(__file__).resolve().parent.parent / "admin-static"
ADMIN_INDEX = ADMIN_STATIC_DIR / "index.html"

if ADMIN_STATIC_DIR.exists() and (ADMIN_STATIC_DIR / "assets").exists():
    fastapi_app.mount(
        "/admin/assets",
        StaticFiles(directory=str(ADMIN_STATIC_DIR / "assets")),
        name="admin-assets",
    )


@fastapi_app.get("/admin")
@fastapi_app.get("/admin/")
@fastapi_app.get("/admin/{full_path:path}")
async def admin_spa(full_path: str = "") -> Any:
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not found")
    if not ADMIN_INDEX.exists():
        return JSONResponse(
            {"detail": "Admin UI not built. Run `cd admin-ui && npm install && npm run build`."},
            status_code=503,
        )
    return FileResponse(str(ADMIN_INDEX))


# ---------------------------------------------------------------------------
# Wrap with ASGI-level logging middleware (must NOT use BaseHTTPMiddleware
# because that buffers streaming responses).
# ---------------------------------------------------------------------------

app = make_logging_middleware(fastapi_app)
