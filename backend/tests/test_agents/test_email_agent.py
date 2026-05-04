"""Tests for the Email Agent.

Mocks the LLM client and the registry. The verify_emails MCP server
itself isn't invoked — the registry's `call` is patched to return the
shape verify_emails would return.
"""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agents.email_agent import EmailAgent
from src.llm.client import LLMResponse, LLMToolCall, LLMUsage
from src.schemas.agent import AgentTask
from src.schemas.common import MCPToolResponse


# ── Helpers ─────────────────────────────────────────────────────────────


def _task() -> AgentTask:
    return AgentTask(
        task_id="t1",
        agent="email_agent",
        action="find_email",
        input={"name": "Priya Sharma", "domain": "acme.io"},
    )


def _llm_content(text: str, *, total_tokens: int = 8) -> LLMResponse:
    return LLMResponse(
        content=text,
        tool_calls=None,
        model="qwen/qwen-2.5-3b-instruct",
        usage=LLMUsage(prompt_tokens=4, completion_tokens=4, total_tokens=total_tokens),
    )


def _llm_tool_call(args: dict[str, Any], *, call_id: str = "c1") -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=[
            LLMToolCall(id=call_id, function_name="verify_emails", arguments=args)
        ],
        model="qwen/qwen-2.5-3b-instruct",
        usage=LLMUsage(prompt_tokens=2, completion_tokens=2, total_tokens=4),
    )


def _patch_chat(agent: EmailAgent, *responses) -> AsyncMock:
    mock = AsyncMock(side_effect=list(responses))
    agent.client.chat_completion = mock  # type: ignore[method-assign]
    return mock


def _patch_registry(mocker, *mcp_responses: MCPToolResponse) -> MagicMock:
    fake = MagicMock()
    fake.call = AsyncMock(side_effect=list(mcp_responses))
    mocker.patch("src.mcp_servers.registry", fake)
    return fake


def _verify_response(
    *,
    best_email: str | None,
    confidence: int,
    verification_status: str,
    mx_provider: str | None = None,
    is_catch_all: bool = False,
) -> MCPToolResponse:
    """Shape verify_emails would return on success."""
    return MCPToolResponse(
        status="success",
        data={
            "best_email": best_email,
            "confidence": confidence,
            "verification_status": verification_status,
            "mx_provider": mx_provider,
            "is_catch_all": is_catch_all,
            "candidates": [],
        },
        duration_ms=2,
    )


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_successful_verification_returns_success_with_tool_confidence(mocker) -> None:
    agent = EmailAgent()
    final_json = json.dumps(
        {
            "email": "priya.sharma@acme.io",
            "confidence": 88,
            "verification_status": "verified",
            "mx_provider": "google_workspace",
            "method": "pattern:first.last",
        }
    )
    _patch_chat(
        agent,
        _llm_tool_call({"name": "Priya Sharma", "domain": "acme.io"}),
        _llm_content(final_json, total_tokens=12),
    )
    _patch_registry(
        mocker,
        _verify_response(
            best_email="priya.sharma@acme.io",
            confidence=88,
            verification_status="verified",
            mx_provider="google_workspace",
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.data is not None
    assert result.data["email"] == "priya.sharma@acme.io"
    assert result.confidence == 88
    assert result.confidence_reason == "verify_emails:verified"


@pytest.mark.asyncio
async def test_catch_all_domain_yields_success_at_confidence_55(mocker) -> None:
    """A catch-all domain still produces a deliverable address — keep status=success."""
    agent = EmailAgent()
    final_json = json.dumps(
        {
            "email": "priya.sharma@catchy.io",
            "confidence": 55,
            "verification_status": "catch_all",
            "mx_provider": None,
            "method": "pattern:first.last",
        }
    )
    _patch_chat(
        agent,
        _llm_tool_call({"name": "Priya Sharma", "domain": "catchy.io"}),
        _llm_content(final_json, total_tokens=10),
    )
    _patch_registry(
        mocker,
        _verify_response(
            best_email="priya.sharma@catchy.io",
            confidence=55,
            verification_status="catch_all",
            is_catch_all=True,
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.confidence == 55
    assert result.confidence_reason == "verify_emails:catch_all"


@pytest.mark.asyncio
async def test_no_email_found_returns_partial_status(mocker) -> None:
    agent = EmailAgent()
    final_json = json.dumps(
        {
            "email": None,
            "confidence": 35,
            "verification_status": "all_rejected",
            "mx_provider": None,
            "method": None,
        }
    )
    _patch_chat(
        agent,
        _llm_tool_call({"name": "Ghost Person", "domain": "acme.io"}),
        _llm_content(final_json, total_tokens=8),
    )
    _patch_registry(
        mocker,
        _verify_response(
            best_email=None,
            confidence=35,
            verification_status="all_rejected",
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "partial"
    assert result.data is not None
    assert result.data["email"] is None
    assert "all_rejected" in (result.confidence_reason or "")


@pytest.mark.asyncio
async def test_hallucinated_email_without_tool_use_clamps_confidence_to_20(
    mocker,
) -> None:
    """LLM returns a confident-looking email but skipped the tool entirely."""
    agent = EmailAgent()
    final_json = json.dumps(
        {
            "email": "ceo@acme.io",  # plausible but unverified
            "confidence": 99,         # LLM claims high confidence
            "method": "guess",
            # NOTE: no `verification_status` field — proof the tool wasn't used.
        }
    )
    _patch_chat(agent, _llm_content(final_json, total_tokens=6))
    fake_registry = _patch_registry(mocker)  # no MCP calls expected

    result = await agent.execute(_task())

    assert result.status == "partial"
    assert result.confidence == 20  # hallucination defence overrides LLM's 99
    assert "without proven verification" in (result.confidence_reason or "")
    fake_registry.call.assert_not_called()
