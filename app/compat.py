"""Format conversion between OpenAI/Anthropic/Responses clients and the
unlimited.surf upstream.

The upstream ``/api/chat`` endpoint ALWAYS responds with a private SSE stream
of events shaped like ``{"delta": "..."}``, ``{"finish": true, "reason": ...}``
and ``{"done": true}``, regardless of whether the client asked for streaming.
This module therefore:

* builds the upstream request payload (``message`` + mapped model + effort),
* parses the upstream SSE events,
* aggregates them into plain text for non-streaming responses,
* translates them into standard OpenAI / Anthropic / Responses chunks for
  streaming responses.
"""

import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

DEFAULT_UPSTREAM_MODEL = "gateway-gpt-5"


# ---------------------------------------------------------------------------
# Upstream payload construction
# ---------------------------------------------------------------------------

def map_upstream_model(model: str | None) -> str:
    """Map a client-supplied model id to the unlimited.surf ``gateway-*`` form."""
    if not model:
        return DEFAULT_UPSTREAM_MODEL
    if model.startswith("gateway-"):
        return model
    low = model.lower()
    if low.startswith("claude-"):
        stripped = re.sub(r"-\d{8}$", "", model, flags=re.IGNORECASE)
        return f"gateway-{stripped}"
    if low.startswith("gpt-"):
        return f"gateway-{model}"
    if low.startswith("gemini-"):
        return f"gateway-google-{model[len('gemini-'):]}"
    return model


def reasoning_effort(payload: dict[str, Any]) -> str:
    if payload.get("effort"):
        return str(payload["effort"])
    if isinstance(payload.get("reasoning_effort"), str):
        return payload["reasoning_effort"]
    reasoning = payload.get("reasoning")
    if isinstance(reasoning, dict) and isinstance(reasoning.get("effort"), str):
        return reasoning["effort"]
    return "medium"


def content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part for part in (content_to_text(p) for p in content) if part)
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        if isinstance(content.get("input_text"), str):
            return content["input_text"]
        ctype = content.get("type")
        if ctype == "image_url":
            url = ""
            image_url = content.get("image_url")
            if isinstance(image_url, dict):
                url = str(image_url.get("url") or "")
            return f"[image: {url or 'attached'}]"
        if ctype == "image":
            return "[image attached]"
        if ctype == "tool_result":
            return f"[tool_result {content.get('tool_use_id', '')}] {content_to_text(content.get('content'))}"
        if ctype == "tool_use":
            return f"[tool_use {content.get('name', 'tool')}] {json.dumps(content.get('input', {}), ensure_ascii=False)}"
        if ctype:
            return f"[{ctype}] {json.dumps(content, ensure_ascii=False)}"
    return str(content)


def messages_to_text(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    parts: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role", "user")
        text = content_to_text(message.get("content"))
        if text:
            parts.append(f"{role}: {text}")
    return "\n\n".join(parts)


def input_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") == "message" or item.get("role"):
                    parts.append(f"{item.get('role', 'user')}: {content_to_text(item.get('content'))}")
                elif item.get("type") in ("input_text", "output_text"):
                    parts.append(str(item.get("text", "")))
                else:
                    parts.append(content_to_text(item))
        return "\n\n".join(part for part in parts if part)
    return content_to_text(value)


def openai_chat_to_upstream(payload: dict[str, Any]) -> dict[str, Any]:
    """Build the unlimited.surf request body from an OpenAI chat payload."""
    message = (
        messages_to_text(payload.get("messages"))
        or input_to_text(payload.get("input"))
        or (payload.get("prompt") or "")
    )
    return {
        "message": message,
        "model": map_upstream_model(payload.get("model")),
        "effort": reasoning_effort(payload),
    }


def responses_to_upstream(payload: dict[str, Any]) -> dict[str, Any]:
    """Build the unlimited.surf request body from an OpenAI Responses payload."""
    messages: list[dict[str, Any]] = []
    if payload.get("instructions"):
        messages.append({"role": "system", "content": payload["instructions"]})
    input_text = input_to_text(payload.get("input"))
    if input_text:
        messages.append({"role": "user", "content": input_text})
    return openai_chat_to_upstream({**payload, "messages": messages})


def anthropic_messages_to_upstream(payload: dict[str, Any]) -> dict[str, Any]:
    """Build the unlimited.surf request body from an Anthropic messages payload."""
    parts: list[str] = []
    if payload.get("system"):
        parts.append(f"system: {content_to_text(payload['system'])}")
    if isinstance(payload.get("tools"), list) and payload["tools"]:
        parts.append(f"available tools: {json.dumps(payload['tools'], ensure_ascii=False)}")
    body_text = messages_to_text(payload.get("messages"))
    if body_text:
        parts.append(body_text)
    message = "\n\n".join(part for part in parts if part)
    return {
        "message": message,
        "model": map_upstream_model(payload.get("model")),
        "effort": reasoning_effort(payload),
    }


# ---------------------------------------------------------------------------
# Model list normalization
# ---------------------------------------------------------------------------

def normalize_model_list(upstream_data: Any) -> dict[str, Any]:
    if isinstance(upstream_data, dict) and upstream_data.get("object") == "list" and isinstance(upstream_data.get("data"), list):
        return upstream_data

    raw_models: list[Any]
    if isinstance(upstream_data, dict):
        raw_models = upstream_data.get("data") or upstream_data.get("models") or []
    elif isinstance(upstream_data, list):
        raw_models = upstream_data
    else:
        raw_models = []

    models = []
    for item in raw_models:
        if isinstance(item, str):
            model_id = item
            owned_by = "unlimited.surf"
        elif isinstance(item, dict):
            model_id = item.get("id") or item.get("name") or item.get("model")
            owned_by = item.get("owned_by") or item.get("provider") or "unlimited.surf"
        else:
            continue
        if model_id:
            models.append(
                {
                    "id": model_id,
                    "object": "model",
                    "created": 0,
                    "owned_by": owned_by,
                }
            )

    return {"object": "list", "data": models}


# ---------------------------------------------------------------------------
# Upstream SSE parsing
# ---------------------------------------------------------------------------

def parse_sse_data(line: str) -> dict[str, Any] | None:
    """Parse a single ``data: <json>`` SSE line into a dict (or None)."""
    stripped = line.strip()
    if not stripped or not stripped.startswith("data:"):
        return None
    data_text = stripped[len("data:"):].strip()
    if not data_text or data_text == "[DONE]":
        return None
    try:
        parsed = json.loads(data_text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


async def iter_upstream_events(byte_stream: AsyncIterator[bytes]) -> AsyncIterator[dict[str, Any]]:
    """Yield upstream SSE events from a raw byte stream."""
    buffer = ""
    async for chunk in byte_stream:
        buffer += chunk.decode("utf-8", errors="replace")
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            event = parse_sse_data(line)
            if event is not None:
                yield event
    if buffer:
        event = parse_sse_data(buffer)
        if event is not None:
            yield event


async def collect_upstream_result(byte_stream: AsyncIterator[bytes]) -> dict[str, Any]:
    """Consume an upstream SSE stream and aggregate it into text + finish reason.

    Also surfaces any ``error`` event embedded in the stream (e.g. unlimited.surf
    returns ``data: {"error": "Request failed with status code 429"}`` inside an
    HTTP 200 SSE response). Callers should check the returned dict's ``error``
    key and translate it to an HTTP error response so clients see the real cause
    instead of an empty 200.
    """
    text_parts: list[str] = []
    finish_reason = "stop"
    seen_finish = False
    upstream_error: str | None = None
    async for event in iter_upstream_events(byte_stream):
        if event.get("error"):
            upstream_error = str(event["error"])
            continue
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            text_parts.append(delta)
        if event.get("finish"):
            seen_finish = True
            if event.get("reason"):
                finish_reason = str(event["reason"])
    result: dict[str, Any] = {
        "text": "".join(text_parts),
        "finish_reason": finish_reason,
        "finished": seen_finish,
    }
    if upstream_error:
        result["error"] = upstream_error
    return result


# ---------------------------------------------------------------------------
# Stop reason mapping + usage estimation
# ---------------------------------------------------------------------------

def openai_stop_reason(reason: str | None) -> str:
    if not reason:
        return "stop"
    if reason == "max_tokens":
        return "length"
    if reason == "tool_use":
        return "tool_calls"
    if reason == "end_turn":
        return "stop"
    return reason


def anthropic_stop_reason(reason: str | None) -> str:
    if not reason or reason == "stop":
        return "end_turn"
    if reason == "length":
        return "max_tokens"
    if reason == "tool_calls":
        return "tool_use"
    return reason


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def openai_usage(input_text: str, output_text: str) -> dict[str, int]:
    prompt = estimate_tokens(input_text)
    completion = estimate_tokens(output_text)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }


# ---------------------------------------------------------------------------
# Non-streaming response builders
# ---------------------------------------------------------------------------

def build_openai_chat_completion(
    result: dict[str, Any], model: str | None, input_text: str = ""
) -> dict[str, Any]:
    text = result.get("text", "")
    return {
        "id": f"chatcmpl_{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model or "",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "logprobs": None,
                "finish_reason": openai_stop_reason(result.get("finish_reason")),
            }
        ],
        "usage": openai_usage(input_text, text),
        "system_fingerprint": "unlimited2api",
    }


def build_anthropic_message(
    result: dict[str, Any], model: str | None, input_text: str = ""
) -> dict[str, Any]:
    text = result.get("text", "")
    return {
        "id": f"msg_{uuid.uuid4().hex}",
        "type": "message",
        "role": "assistant",
        "model": model or "",
        "content": [{"type": "text", "text": text}],
        "stop_reason": anthropic_stop_reason(result.get("finish_reason")),
        "stop_sequence": None,
        "usage": {
            "input_tokens": estimate_tokens(input_text),
            "output_tokens": estimate_tokens(text),
        },
    }


def build_responses(
    result: dict[str, Any], model: str | None, input_text: str = ""
) -> dict[str, Any]:
    text = result.get("text", "")
    input_tokens = estimate_tokens(input_text)
    output_tokens = estimate_tokens(text)
    return {
        "id": f"resp_{uuid.uuid4().hex}",
        "object": "response",
        "created_at": int(time.time()),
        "status": "completed",
        "model": model or "",
        "output": [
            {
                "id": f"msg_{uuid.uuid4().hex}",
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        ],
        "output_text": text,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


# ---------------------------------------------------------------------------
# Streaming transformers: upstream SSE -> target SSE bytes
# ---------------------------------------------------------------------------

def _sse_data(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


def _sse_event(event: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")


async def openai_chat_stream_bytes(
    byte_stream: AsyncIterator[bytes], model: str | None = None
) -> AsyncIterator[bytes]:
    """Translate an upstream SSE stream into OpenAI chat.completion.chunk SSE."""
    chat_id = f"chatcmpl_{uuid.uuid4().hex}"
    created = int(time.time())

    def delta_chunk(delta: dict[str, Any], finish_reason: str | None = None) -> dict[str, Any]:
        return {
            "id": chat_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model or "",
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }

    yield _sse_data(delta_chunk({"role": "assistant", "content": ""}, None))
    finished = False
    async for event in iter_upstream_events(byte_stream):
        if event.get("error"):
            # Embed the upstream error in an OpenAI-style error chunk so the
            # client sees the real cause (e.g. 429) instead of an empty stream.
            yield _sse_data({
                "id": chat_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model or "",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "error"}],
                "error": {
                    "message": f"Upstream error: {event['error']}",
                    "type": "upstream_error",
                    "code": "upstream_429" if "429" in str(event["error"]) else "upstream_error",
                },
            })
            yield b"data: [DONE]\n\n"
            return
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            yield _sse_data(delta_chunk({"content": delta}, None))
        if event.get("finish") or event.get("done"):
            yield _sse_data(delta_chunk({}, openai_stop_reason(event.get("reason"))))
            yield b"data: [DONE]\n\n"
            finished = True
            return
    if not finished:
        yield _sse_data(delta_chunk({}, "stop"))
        yield b"data: [DONE]\n\n"


async def anthropic_message_stream_bytes(
    byte_stream: AsyncIterator[bytes], model: str | None = None
) -> AsyncIterator[bytes]:
    """Translate an upstream SSE stream into Anthropic message SSE events."""
    message_id = f"msg_{uuid.uuid4().hex}"
    yield _sse_event(
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "model": model or "",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": 0},
            },
        },
    )
    yield _sse_event(
        "content_block_start",
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    )
    finish_reason: str | None = None
    async for event in iter_upstream_events(byte_stream):
        if event.get("error"):
            # Surface upstream error as an Anthropic error event so the client
            # can display the real cause (e.g. 429) instead of a silent stream.
            yield _sse_event(
                "error",
                {
                    "type": "error",
                    "error": {
                        "type": "overloaded_error" if "429" in str(event["error"]) else "api_error",
                        "message": f"Upstream error: {event['error']}",
                    },
                },
            )
            return
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            yield _sse_event(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": delta},
                },
            )
        if event.get("finish") or event.get("done"):
            finish_reason = event.get("reason")
            break
    yield _sse_event("content_block_stop", {"type": "content_block_stop", "index": 0})
    yield _sse_event(
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": anthropic_stop_reason(finish_reason), "stop_sequence": None},
            "usage": {"output_tokens": 0},
        },
    )
    yield _sse_event("message_stop", {"type": "message_stop"})


async def responses_stream_bytes(
    byte_stream: AsyncIterator[bytes], model: str | None = None
) -> AsyncIterator[bytes]:
    """Translate an upstream SSE stream into OpenAI Responses SSE events."""
    response_id = f"resp_{uuid.uuid4().hex}"
    created = int(time.time())
    output_id = f"msg_{uuid.uuid4().hex}"

    yield _sse_event(
        "response.created",
        {
            "type": "response.created",
            "response": {
                "id": response_id,
                "object": "response",
                "created_at": created,
                "status": "in_progress",
                "model": model or "",
                "output": [],
            },
        },
    )
    yield _sse_event(
        "response.output_item.added",
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {
                "id": output_id,
                "type": "message",
                "status": "in_progress",
                "role": "assistant",
                "content": [],
            },
        },
    )
    yield _sse_event(
        "response.content_part.added",
        {
            "type": "response.content_part.added",
            "item_id": output_id,
            "output_index": 0,
            "content_index": 0,
            "part": {"type": "output_text", "text": "", "annotations": []},
        },
    )
    async for event in iter_upstream_events(byte_stream):
        if event.get("error"):
            # Surface upstream error as a failed response event so the client
            # can display the real cause (e.g. 429) instead of an empty stream.
            yield _sse_event(
                "response.failed",
                {
                    "type": "response.failed",
                    "response": {
                        "id": response_id,
                        "object": "response",
                        "created_at": created,
                        "status": "failed",
                        "model": model or "",
                        "error": {
                            "code": "upstream_429" if "429" in str(event["error"]) else "upstream_error",
                            "message": f"Upstream error: {event['error']}",
                        },
                    },
                },
            )
            return
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            yield _sse_event(
                "response.output_text.delta",
                {
                    "type": "response.output_text.delta",
                    "item_id": output_id,
                    "output_index": 0,
                    "content_index": 0,
                    "delta": delta,
                },
            )
        if event.get("finish") or event.get("done"):
            break
    yield _sse_event(
        "response.output_text.done",
        {
            "type": "response.output_text.done",
            "item_id": output_id,
            "output_index": 0,
            "content_index": 0,
            "text": "",
        },
    )
    yield _sse_event(
        "response.content_part.done",
        {
            "type": "response.content_part.done",
            "item_id": output_id,
            "output_index": 0,
            "content_index": 0,
            "part": {"type": "output_text", "text": "", "annotations": []},
        },
    )
    yield _sse_event(
        "response.output_item.done",
        {
            "type": "response.output_item.done",
            "output_index": 0,
            "item": {
                "id": output_id,
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [],
            },
        },
    )
    yield _sse_event(
        "response.completed",
        {
            "type": "response.completed",
            "response": {
                "id": response_id,
                "object": "response",
                "created_at": created,
                "status": "completed",
                "model": model or "",
            },
        },
    )
    yield b"data: [DONE]\n\n"
