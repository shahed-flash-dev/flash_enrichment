"""Tests for the BaseAgent tool-calling loop.

The OpenRouterClient is mocked at the instance level (`agent.client`)
and the registry's `call` is patched the same way as in the DDG search
tests. A `_DummyAgent` subclass supplies a deterministic
`_process_result` so tests can focus on loop semantics.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agents.base_agent import BaseAgent
from src.llm.client import LLMError, LLMRateLimitError, LLMResponse, LLMToolCall, LLMUsage
from src.schemas.agent import AgentResult, AgentTask
from src.schemas.common import MCPToolResponse


# ── Dummy agent under test ──────────────────────────────────────────────


class _DummyAgent(BaseAgent):
    name = "manager"  # so get_model_for_agent resolves to a real value
    system_prompt = "you are a test agent"
    tools: list[str] = []  # tests that need tools patch this

    async def _process_result(
        self, task: AgentTask, final_content: str
    ) -> AgentResult:
        return AgentResult(
            task_id=task.task_id,
            agent=self.name,
            status="success",
            data={"echo": final_content},
            confidence=80,
            confidence_reason="test",
            tokens_used=0,  # base will overwrite
            method_log=["parsed:json"],  # base will prepend tool log
            error_message=None,
        )


def _task() -> AgentTask:
    return AgentTask(
        task_id="t1",
        agent="manager",
        action="do_thing",
        input={"x": 1},
    )


def _llm_content(text: str, *, total_tokens: int = 12) -> LLMResponse:
    return LLMResponse(
        content=text,
        tool_calls=None,
        model="qwen/qwen-2.5-72b-instruct",
        usage=LLMUsage(
            prompt_tokens=8, completion_tokens=4, total_tokens=total_tokens
        ),
    )


def _llm_tool_call(
    name: str, args: dict[str, Any], *, call_id: str = "call_1", total_tokens: int = 5
) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=[LLMToolCall(id=call_id, function_name=name, arguments=args)],
        model="qwen/qwen-2.5-72b-instruct",
        usage=LLMUsage(
            prompt_tokens=3, completion_tokens=2, total_tokens=total_tokens
        ),
    )


def _llm_two_tool_calls(total_tokens: int = 6) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=[
            LLMToolCall(id="call_a", function_name="db_cache", arguments={"action": "lookup_company", "domain": "x"}),
            LLMToolCall(id="call_b", function_name="ddg_search", arguments={"query": "x"}),
        ],
        model="qwen/qwen-2.5-72b-instruct",
        usage=LLMUsage(
            prompt_tokens=4, completion_tokens=2, total_tokens=total_tokens
        ),
    )


def _llm_empty(total_tokens: int = 1) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=None,
        model="qwen/qwen-2.5-72b-instruct",
        usage=LLMUsage(prompt_tokens=1, completion_tokens=0, total_tokens=total_tokens),
    )


def _patch_chat(agent: _DummyAgent, *responses) -> AsyncMock:
    """Replace the client's chat_completion with a scripted AsyncMock."""
    mock = AsyncMock(side_effect=list(responses))
    agent.client.chat_completion = mock  # type: ignore[method-assign]
    return mock


def _patch_registry(mocker, *responses: MCPToolResponse) -> MagicMock:
    """Patch the registry singleton with scripted call() returns."""
    fake = MagicMock()
    fake.call = AsyncMock(side_effect=list(responses))
    # Patch attribute on the package so the lazy import inside
    # BaseAgent.execute resolves to our mock.
    mocker.patch("src.mcp_servers.registry", fake)
    return fake


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_simple_completion_with_no_tools(mocker) -> None:
    agent = _DummyAgent()
    chat = _patch_chat(agent, _llm_content("done", total_tokens=12))
    _patch_registry(mocker)  # tools list is empty; registry not invoked

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.data == {"echo": "done"}
    assert result.tokens_used == 12
    # Subclass-supplied entries come AFTER tool log (tool log empty here).
    assert result.method_log == ["parsed:json"]
    chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_one_tool_call_cycle_feeds_result_back_to_llm(mocker) -> None:
    agent = _DummyAgent()
    agent.tools = []  # tool defs not required; LLM mock decides what to call
    chat = _patch_chat(
        agent,
        _llm_tool_call("ddg_search", {"query": "acme"}, total_tokens=5),
        _llm_content("final answer", total_tokens=10),
    )
    fake_registry = _patch_registry(
        mocker,
        MCPToolResponse(
            status="success",
            data={"results": [{"title": "t", "url": "u", "snippet": "s"}]},
            duration_ms=1,
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    # Token totals accumulate across iterations.
    assert result.tokens_used == 15
    # Tool log records what happened, then subclass interpretation.
    assert result.method_log == ["ddg_search:success", "parsed:json"]
    fake_registry.call.assert_awaited_once_with("ddg_search", {"query": "acme"})

    # Inspect the second LLM call's messages: should contain the
    # assistant tool_calls message, then the tool result message.
    second_call_kwargs = chat.await_args_list[1].kwargs
    msgs = second_call_kwargs["messages"]
    assert msgs[-2]["role"] == "assistant"
    assert msgs[-2]["tool_calls"][0]["id"] == "call_1"
    # arguments serialised back to JSON string for the API.
    assert isinstance(msgs[-2]["tool_calls"][0]["function"]["arguments"], str)
    assert msgs[-1]["role"] == "tool"
    assert msgs[-1]["tool_call_id"] == "call_1"


@pytest.mark.asyncio
async def test_multi_tool_call_in_one_response_dispatches_all(mocker) -> None:
    agent = _DummyAgent()
    chat = _patch_chat(
        agent,
        _llm_two_tool_calls(total_tokens=6),
        _llm_content("done", total_tokens=4),
    )
    fake_registry = _patch_registry(
        mocker,
        MCPToolResponse(status="success", data={"hit": False}, duration_ms=1),
        MCPToolResponse(
            status="success", data={"results": []}, duration_ms=1
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    assert fake_registry.call.await_count == 2
    # Tool log preserves the order in which the calls executed.
    assert result.method_log[:2] == ["db_cache:success", "ddg_search:success"]
    assert result.tokens_used == 10


@pytest.mark.asyncio
async def test_max_iterations_exceeded_returns_failure(mocker) -> None:
    agent = _DummyAgent()
    agent.max_iterations = 3
    # Always return a tool call — the loop never terminates with content.
    chat = _patch_chat(
        agent,
        _llm_tool_call("db_cache", {"action": "lookup_company", "domain": "x"}, call_id="c1"),
        _llm_tool_call("db_cache", {"action": "lookup_company", "domain": "x"}, call_id="c2"),
        _llm_tool_call("db_cache", {"action": "lookup_company", "domain": "x"}, call_id="c3"),
    )
    _patch_registry(
        mocker,
        MCPToolResponse(status="success", data={"hit": False}, duration_ms=1),
        MCPToolResponse(status="success", data={"hit": False}, duration_ms=1),
        MCPToolResponse(status="success", data={"hit": False}, duration_ms=1),
    )

    result = await agent.execute(_task())

    assert result.status == "failed"
    assert "max iterations" in (result.error_message or "").lower()
    assert chat.await_count == 3
    # Tool log captures all three calls.
    assert len(result.method_log or []) == 3


@pytest.mark.asyncio
async def test_llm_error_returns_failure_result(mocker) -> None:
    agent = _DummyAgent()
    _patch_chat(agent, LLMError("boom"))  # AsyncMock raises when side_effect is exception
    _patch_registry(mocker)

    # AsyncMock raises Exception side_effects automatically, but we
    # passed a single value — re-build with explicit raise:
    agent.client.chat_completion = AsyncMock(side_effect=LLMError("boom"))  # type: ignore[method-assign]

    result = await agent.execute(_task())

    assert result.status == "failed"
    assert "boom" in (result.error_message or "")


@pytest.mark.asyncio
async def test_rate_limit_triggers_one_retry_then_succeeds(mocker) -> None:
    agent = _DummyAgent()
    # First call: rate-limit. Second call (the retry): success.
    agent.client.chat_completion = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            LLMRateLimitError("slow down", retry_after=2),
            _llm_content("after retry", total_tokens=7),
        ]
    )
    _patch_registry(mocker)

    sleep_mock = AsyncMock()
    mocker.patch("src.agents.base_agent.asyncio.sleep", sleep_mock)

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.data == {"echo": "after retry"}
    sleep_mock.assert_awaited_once_with(2)
    # The retry doesn't burn an iteration — only the successful call counts.
    assert agent.client.chat_completion.await_count == 2


@pytest.mark.asyncio
async def test_tool_error_is_fed_back_not_fatal(mocker) -> None:
    """An MCPToolResponse(status='error') flows back as the tool result;
    the agent gets a chance to recover."""
    agent = _DummyAgent()
    chat = _patch_chat(
        agent,
        _llm_tool_call("db_cache", {"action": "lookup_company", "domain": "x"}),
        _llm_content("recovered", total_tokens=8),
    )
    _patch_registry(
        mocker,
        MCPToolResponse(
            status="error",
            error_message="db down",
            duration_ms=0,
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"  # the agent recovered
    assert result.method_log[0] == "db_cache:error"

    # The tool result message fed back contains the error JSON.
    second_call_messages = chat.await_args_list[1].kwargs["messages"]
    tool_msg = next(m for m in second_call_messages if m["role"] == "tool")
    assert "db down" in tool_msg["content"]
    assert '"status": "error"' in tool_msg["content"]
