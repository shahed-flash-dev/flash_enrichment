"""Tests for the Manager Agent.

Mocks only the LLM client — the Manager doesn't talk to MCP tools, so
the registry never gets touched.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from src.agents.manager_agent import ManagerAgent
from src.llm.client import LLMResponse, LLMUsage
from src.schemas.agent import AgentTask


def _task(message: str = "Find CTOs and their emails for all companies.") -> AgentTask:
    return AgentTask(
        task_id="m1",
        agent="manager",
        action="plan_enrichment",
        input={
            "message": message,
            "available_columns": ["company_name", "domain"],
            "lead_count": 5,
        },
    )


def _llm_content(text: str, *, total_tokens: int = 24) -> LLMResponse:
    return LLMResponse(
        content=text,
        tool_calls=None,
        model="qwen/qwen-2.5-72b-instruct",
        usage=LLMUsage(
            prompt_tokens=18, completion_tokens=6, total_tokens=total_tokens
        ),
    )


def _patch_chat(agent: ManagerAgent, response: LLMResponse) -> AsyncMock:
    mock = AsyncMock(return_value=response)
    agent.client.chat_completion = mock  # type: ignore[method-assign]
    return mock


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_valid_plan_is_returned_with_success_status() -> None:
    agent = ManagerAgent()
    plan_text = json.dumps(
        {
            "plan": [
                {
                    "agent": "people_finder",
                    "action": "find_person",
                    "params": {
                        "company_domain": "acme.io",
                        "company_name": "Acme",
                        "target_role": "CTO",
                    },
                },
                {
                    "agent": "email_agent",
                    "action": "find_email",
                    "depends_on": "people_finder",
                    "params": {"domain": "acme.io"},
                },
            ],
            "summary": "Finding CTOs and their emails for all companies.",
        }
    )
    _patch_chat(agent, _llm_content(plan_text))

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.data is not None
    assert isinstance(result.data["plan"], list)
    assert len(result.data["plan"]) == 2
    assert result.data["plan"][0]["agent"] == "people_finder"
    assert result.data["plan"][1]["agent"] == "email_agent"
    assert result.data["summary"].startswith("Finding CTOs")
    assert result.tokens_used == 24


@pytest.mark.asyncio
async def test_clarification_request_is_returned_with_partial_status() -> None:
    agent = ManagerAgent()
    _patch_chat(
        agent,
        _llm_content(
            json.dumps({"clarification": "Which role should I look for?"})
        ),
    )

    result = await agent.execute(_task(message="enrich these"))

    assert result.status == "partial"
    assert result.data is not None
    assert result.data["clarification"] == "Which role should I look for?"


@pytest.mark.asyncio
async def test_invalid_json_yields_failed_status() -> None:
    agent = ManagerAgent()
    _patch_chat(
        agent,
        _llm_content("Sure, I'll find the CTOs! Let me start by..."),
    )

    result = await agent.execute(_task())

    assert result.status == "failed"
    assert "JSON" in (result.error_message or "")


@pytest.mark.asyncio
async def test_plan_with_depends_on_is_preserved_through_validation() -> None:
    agent = ManagerAgent()
    plan_text = json.dumps(
        {
            "plan": [
                {
                    "agent": "people_finder",
                    "action": "find_person",
                    "params": {"target_role": "CMO"},
                },
                {
                    "agent": "email_agent",
                    "action": "find_email",
                    "depends_on": "people_finder",
                    "params": {},
                },
            ],
            "summary": "Find CMOs and emails.",
        }
    )
    _patch_chat(agent, _llm_content(plan_text))

    result = await agent.execute(_task(message="find CMOs"))

    assert result.status == "success"
    assert result.data is not None
    second = result.data["plan"][1]
    assert second["agent"] == "email_agent"
    assert second["depends_on"] == "people_finder"
    # Default empty params survive serialization.
    assert second["params"] == {}
