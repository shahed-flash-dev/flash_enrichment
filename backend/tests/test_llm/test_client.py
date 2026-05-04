"""Tests for the OpenRouter chat-completion client.

`respx` mocks the HTTP layer end-to-end — the real client builds and
sends a request, the mock intercepts it, and we assert against the
parsed `LLMResponse`. No real network.
"""
from __future__ import annotations

import json

import httpx
import pytest
import respx

from src.config import settings
from src.llm.client import (
    LLMError,
    LLMRateLimitError,
    LLMToolCall,
    OpenRouterClient,
)


_URL = f"{settings.openrouter_base_url.rstrip('/')}/chat/completions"


def _ok_payload(
    *,
    content: str | None = "hello",
    tool_calls: list[dict] | None = None,
    model: str = "qwen/qwen-2.5-72b-instruct",
    prompt_tokens: int = 10,
    completion_tokens: int = 4,
) -> dict:
    """Build an OpenAI-format successful response body."""
    message: dict = {"role": "assistant"}
    if content is not None:
        message["content"] = content
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-test",
        "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_successful_chat_completion_returns_parsed_content() -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(_URL).respond(200, json=_ok_payload(content="the answer"))

        response = await OpenRouterClient().chat_completion(
            messages=[{"role": "user", "content": "ping"}],
            model="qwen/qwen-2.5-72b-instruct",
        )

    assert response.content == "the answer"
    assert response.tool_calls is None
    assert response.usage.total_tokens == 14
    assert response.model == "qwen/qwen-2.5-72b-instruct"
    assert response.raw_response is not None  # full payload retained


@pytest.mark.asyncio
async def test_tool_call_response_is_parsed_into_llm_tool_call() -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(_URL).respond(
            200,
            json=_ok_payload(
                content=None,
                tool_calls=[
                    {
                        "id": "call_abc",
                        "type": "function",
                        "function": {
                            "name": "ddg_search",
                            "arguments": json.dumps(
                                {"query": "acme cto", "max_results": 3}
                            ),
                        },
                    }
                ],
            ),
        )

        response = await OpenRouterClient().chat_completion(
            messages=[{"role": "user", "content": "find people"}],
            model="qwen/qwen-2.5-72b-instruct",
        )

    assert response.content is None
    assert response.tool_calls is not None
    assert len(response.tool_calls) == 1
    tc = response.tool_calls[0]
    assert isinstance(tc, LLMToolCall)
    assert tc.id == "call_abc"
    assert tc.function_name == "ddg_search"
    assert tc.arguments == {"query": "acme cto", "max_results": 3}


@pytest.mark.asyncio
async def test_malformed_arguments_default_to_empty_dict() -> None:
    """Bad JSON in tool call arguments must not crash the client."""
    with respx.mock(assert_all_called=True) as mock:
        mock.post(_URL).respond(
            200,
            json=_ok_payload(
                content=None,
                tool_calls=[
                    {
                        "id": "call_xyz",
                        "type": "function",
                        "function": {
                            "name": "ddg_search",
                            "arguments": "{not valid json",
                        },
                    }
                ],
            ),
        )

        response = await OpenRouterClient().chat_completion(
            messages=[{"role": "user", "content": "x"}],
            model="qwen/qwen-2.5-72b-instruct",
        )

    assert response.tool_calls is not None
    assert response.tool_calls[0].arguments == {}


@pytest.mark.asyncio
async def test_http_429_raises_rate_limit_error_with_retry_after() -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(_URL).respond(
            429, json={"error": "slow down"}, headers={"Retry-After": "7"}
        )

        with pytest.raises(LLMRateLimitError) as excinfo:
            await OpenRouterClient().chat_completion(
                messages=[{"role": "user", "content": "x"}],
                model="qwen/qwen-2.5-72b-instruct",
            )

    assert excinfo.value.retry_after == 7


@pytest.mark.asyncio
async def test_http_500_raises_llm_error_with_status_in_message() -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(_URL).respond(500, json={"error": "internal"})

        with pytest.raises(LLMError) as excinfo:
            await OpenRouterClient().chat_completion(
                messages=[{"role": "user", "content": "x"}],
                model="qwen/qwen-2.5-72b-instruct",
            )

    msg = str(excinfo.value)
    assert "500" in msg
    assert "internal" in msg


@pytest.mark.asyncio
async def test_timeout_raises_llm_error() -> None:
    with respx.mock(assert_all_called=True) as mock:
        mock.post(_URL).mock(side_effect=httpx.TimeoutException("read timeout"))

        with pytest.raises(LLMError) as excinfo:
            await OpenRouterClient().chat_completion(
                messages=[{"role": "user", "content": "x"}],
                model="qwen/qwen-2.5-72b-instruct",
            )

    assert "timeout" in str(excinfo.value).lower()


def test_format_tools_transforms_mcp_definitions_to_openai_shape() -> None:
    mcp_defs = [
        {
            "name": "ddg_search",
            "description": "Search the web.",
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
        {
            "name": "db_cache",
            "description": "Look up cached enrichment data.",
            "input_schema": {"type": "object"},
        },
    ]
    formatted = OpenRouterClient.format_tools(mcp_defs)

    assert len(formatted) == 2
    assert formatted[0] == {
        "type": "function",
        "function": {
            "name": "ddg_search",
            "description": "Search the web.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    }
    assert formatted[1]["function"]["name"] == "db_cache"
