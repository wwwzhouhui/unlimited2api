from collections.abc import AsyncIterator

from app.compat import (
    anthropic_message_stream_bytes,
    anthropic_messages_to_upstream,
    anthropic_stop_reason,
    build_anthropic_message,
    build_openai_chat_completion,
    build_responses,
    collect_upstream_result,
    map_upstream_model,
    normalize_model_list,
    openai_chat_stream_bytes,
    openai_chat_to_upstream,
    openai_stop_reason,
    parse_sse_data,
    responses_to_upstream,
)

# Mimic the real unlimited.surf /api/chat SSE output.
UPSTREAM_SSE = (
    b'data: {"status":"Thinking..."}\n\n'
    b'data: {"status":"streaming","chatId":"c","streamId":"s"}\n\n'
    b'data: {"delta":"Hi"}\n\n'
    b'data: {"delta":"!"}\n\n'
    b'data: {"finish":true,"reason":"stop"}\n\n'
    b'data: {"done":true}\n\n'
)


async def _aiter(data: bytes) -> AsyncIterator[bytes]:
    yield data


def test_map_upstream_model() -> None:
    assert map_upstream_model("gpt-4o") == "gateway-gpt-4o"
    assert map_upstream_model("claude-opus-4-7-20260101") == "gateway-claude-opus-4-7"
    assert map_upstream_model("gemini-1.5-pro") == "gateway-google-1.5-pro"
    assert map_upstream_model("gateway-gpt-5") == "gateway-gpt-5"
    assert map_upstream_model(None) == "gateway-gpt-5"


def test_openai_chat_to_upstream_uses_message() -> None:
    result = openai_chat_to_upstream(
        {
            "model": "gpt-4o",
            "messages": [
                {"role": "system", "content": "be concise"},
                {"role": "user", "content": "hello"},
            ],
        }
    )
    assert result["message"] == "system: be concise\n\nuser: hello"
    assert result["model"] == "gateway-gpt-4o"
    assert result["effort"] == "medium"
    assert "messages" not in result
    assert "max_tokens" not in result


def test_responses_to_upstream() -> None:
    result = responses_to_upstream({"model": "gpt-4o", "input": "hello", "instructions": "be brief"})
    assert result["message"] == "system: be brief\n\nuser: hello"
    assert result["model"] == "gateway-gpt-4o"


def test_anthropic_messages_to_upstream_includes_system() -> None:
    payload = {
        "model": "claude-3",
        "system": "be concise",
        "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
    }
    result = anthropic_messages_to_upstream(payload)
    assert result["message"] == "system: be concise\n\nuser: hi"
    assert result["model"] == "gateway-claude-3"


def test_normalize_model_list_from_dicts() -> None:
    result = normalize_model_list([{"id": "gateway-gpt-5", "provider": "openai"}])
    assert result["object"] == "list"
    assert result["data"][0]["id"] == "gateway-gpt-5"
    assert result["data"][0]["owned_by"] == "openai"


def test_parse_sse_data() -> None:
    assert parse_sse_data('data: {"delta": "x"}') == {"delta": "x"}
    assert parse_sse_data("data: [DONE]") is None
    assert parse_sse_data(": keepalive") is None
    assert parse_sse_data("data: not-json") is None
    assert parse_sse_data("") is None


def test_stop_reason_mapping() -> None:
    assert openai_stop_reason("stop") == "stop"
    assert openai_stop_reason("max_tokens") == "length"
    assert openai_stop_reason("tool_use") == "tool_calls"
    assert openai_stop_reason("end_turn") == "stop"
    assert anthropic_stop_reason("stop") == "end_turn"
    assert anthropic_stop_reason("length") == "max_tokens"
    assert anthropic_stop_reason("tool_calls") == "tool_use"


async def test_collect_upstream_result() -> None:
    result = await collect_upstream_result(_aiter(UPSTREAM_SSE))
    assert result["text"] == "Hi!"
    assert result["finish_reason"] == "stop"
    assert result["finished"] is True


async def test_collect_upstream_result_surfaces_error() -> None:
    """When the upstream embeds an error event (e.g. 429), it should be surfaced."""
    error_stream = (
        b'data: {"status":"Thinking..."}\n\n'
        b'data: {"error":"Request failed with status code 429"}\n\n'
    )
    result = await collect_upstream_result(_aiter(error_stream))
    assert result["error"] == "Request failed with status code 429"
    assert result["text"] == ""


async def test_openai_chat_stream_bytes_surfaces_upstream_error() -> None:
    """OpenAI streaming clients should see an error chunk, not an empty stream."""
    error_stream = b'data: {"error":"Request failed with status code 429"}\n\n'
    chunks = [c async for c in openai_chat_stream_bytes(_aiter(error_stream), "gateway-gpt-5")]
    raw = b"".join(chunks).decode("utf-8")
    assert '"error"' in raw
    assert "upstream_429" in raw
    assert "[DONE]" in raw


async def test_anthropic_message_stream_bytes_surfaces_upstream_error() -> None:
    """Anthropic streaming clients should see an error event."""
    from app.compat import anthropic_message_stream_bytes

    error_stream = b'data: {"error":"Request failed with status code 429"}\n\n'
    chunks = [c async for c in anthropic_message_stream_bytes(_aiter(error_stream), "gateway-claude-opus-4-7")]
    raw = b"".join(chunks).decode("utf-8")
    assert "event: error" in raw
    assert "overloaded_error" in raw
    assert "Request failed with status code 429" in raw


async def test_openai_chat_stream_bytes_emits_standard_chunks() -> None:
    chunks = [c async for c in openai_chat_stream_bytes(_aiter(UPSTREAM_SSE), "gateway-gpt-4o")]
    raw = b"".join(chunks).decode("utf-8")

    assert "chat.completion.chunk" in raw
    # status events are dropped, only delta content is forwarded
    assert "Thinking" not in raw
    assert "Hi" in raw
    assert "!" in raw
    assert '"finish_reason"' in raw
    assert raw.endswith("data: [DONE]\n\n")


async def test_anthropic_message_stream_bytes_emits_lifecycle_events() -> None:
    chunks = [c async for c in anthropic_message_stream_bytes(_aiter(UPSTREAM_SSE), "claude-3")]
    raw = b"".join(chunks).decode("utf-8")

    assert "event: message_start" in raw
    assert "event: content_block_delta" in raw
    assert '"text_delta"' in raw
    assert "event: content_block_stop" in raw
    assert "event: message_delta" in raw
    assert "event: message_stop" in raw


def test_build_openai_chat_completion_has_choices() -> None:
    result = build_openai_chat_completion({"text": "hello", "finish_reason": "stop"}, "gateway-gpt-4o")
    assert result["object"] == "chat.completion"
    assert result["choices"][0]["message"]["content"] == "hello"
    assert result["choices"][0]["finish_reason"] == "stop"
    assert "usage" in result


def test_build_anthropic_message() -> None:
    result = build_anthropic_message({"text": "hello", "finish_reason": "stop"}, "claude-3")
    assert result["type"] == "message"
    assert result["content"][0]["text"] == "hello"
    assert result["stop_reason"] == "end_turn"


def test_build_responses() -> None:
    result = build_responses({"text": "hello", "finish_reason": "stop"}, "gpt-4o")
    assert result["object"] == "response"
    assert result["output"][0]["content"][0]["text"] == "hello"
    assert result["status"] == "completed"
