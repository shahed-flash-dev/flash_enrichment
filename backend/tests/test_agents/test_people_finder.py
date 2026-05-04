"""Tests for the People Finder agent.

Mocks both the LLM client (`agent.client.chat_completion`) and the MCP
registry's `call`. No real LLM, no real DDG, no real crawling.
"""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agents.people_finder import PeopleFinderAgent
from src.llm.client import LLMResponse, LLMToolCall, LLMUsage
from src.schemas.agent import AgentTask
from src.schemas.common import MCPToolResponse


# ── Helpers ─────────────────────────────────────────────────────────────


def _task(company_domain: str = "acme.io", role: str = "CTO") -> AgentTask:
    return AgentTask(
        task_id="t1",
        agent="people_finder",
        action="find_person",
        input={
            "company_name": "Acme Corp",
            "company_domain": company_domain,
            "target_role": role,
        },
    )


def _llm_content(text: str, *, total_tokens: int = 10) -> LLMResponse:
    return LLMResponse(
        content=text,
        tool_calls=None,
        model="qwen/qwen-2.5-14b-instruct",
        usage=LLMUsage(prompt_tokens=6, completion_tokens=4, total_tokens=total_tokens),
    )


def _llm_tool_call(
    name: str,
    args: dict[str, Any],
    *,
    call_id: str = "call_x",
    total_tokens: int = 4,
) -> LLMResponse:
    return LLMResponse(
        content=None,
        tool_calls=[LLMToolCall(id=call_id, function_name=name, arguments=args)],
        model="qwen/qwen-2.5-14b-instruct",
        usage=LLMUsage(prompt_tokens=2, completion_tokens=2, total_tokens=total_tokens),
    )


def _patch_chat(agent: PeopleFinderAgent, *responses) -> AsyncMock:
    mock = AsyncMock(side_effect=list(responses))
    agent.client.chat_completion = mock  # type: ignore[method-assign]
    return mock


def _patch_registry(mocker, *mcp_responses: MCPToolResponse) -> MagicMock:
    fake = MagicMock()
    fake.call = AsyncMock(side_effect=list(mcp_responses))
    mocker.patch("src.mcp_servers.registry", fake)
    return fake


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_successful_find_via_official_team_page(mocker) -> None:
    """db_cache miss → ddg_search → web_crawl → JSON answer with company-domain
    source_url scores 90."""
    agent = PeopleFinderAgent()
    final_json = json.dumps(
        {
            "name": "Priya Sharma",
            "title": "CTO",
            "linkedin_url": "https://linkedin.com/in/priya-sharma",
            "source_url": "https://acme.io/team/priya",
            "confidence_reason": "Listed on official team page.",
        }
    )
    chat = _patch_chat(
        agent,
        _llm_tool_call("db_cache", {"action": "lookup_person", "domain": "acme.io", "role": "CTO"}, call_id="c1"),
        _llm_tool_call("ddg_search", {"query": "Acme Corp CTO"}, call_id="c2"),
        _llm_tool_call("web_crawl", {"url": "https://acme.io/team"}, call_id="c3"),
        _llm_content(final_json, total_tokens=18),
    )
    fake_registry = _patch_registry(
        mocker,
        MCPToolResponse(status="success", data={"hit": False}, duration_ms=1),
        MCPToolResponse(
            status="success",
            data={"results": [{"title": "Team", "url": "https://acme.io/team", "snippet": "Priya Sharma, CTO"}]},
            duration_ms=1,
        ),
        MCPToolResponse(
            status="success",
            data={"text": "Priya Sharma — Chief Technology Officer"},
            duration_ms=1,
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.data is not None
    assert result.data["name"] == "Priya Sharma"
    assert result.data["title"] == "CTO"
    assert result.data["source_url"] == "https://acme.io/team/priya"
    assert result.confidence == 90  # company-domain match
    assert chat.await_count == 4
    assert fake_registry.call.await_count == 3
    # Tool log records every MCP call before subclass entries.
    assert result.method_log[:3] == [
        "db_cache:success",
        "ddg_search:success",
        "web_crawl:success",
    ]


@pytest.mark.asyncio
async def test_cache_hit_returns_immediately_with_one_tool_call(mocker) -> None:
    """db_cache returns hit; LLM returns the cached record in JSON form."""
    agent = PeopleFinderAgent()
    final_json = json.dumps(
        {
            "name": "Priya Sharma",
            "title": "CTO",
            "linkedin_url": "https://linkedin.com/in/priya-sharma",
            "source_url": "https://linkedin.com/in/priya-sharma",
            "confidence_reason": "Cached from prior LinkedIn lookup.",
        }
    )
    _patch_chat(
        agent,
        _llm_tool_call("db_cache", {"action": "lookup_person", "domain": "acme.io", "role": "CTO"}),
        _llm_content(final_json, total_tokens=12),
    )
    fake_registry = _patch_registry(
        mocker,
        MCPToolResponse(
            status="success",
            data={
                "hit": True,
                "data": {"name": "Priya Sharma", "title": "CTO"},
                "freshness": "fresh",
            },
            duration_ms=1,
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    assert result.confidence == 80  # LinkedIn source URL
    assert fake_registry.call.await_count == 1  # only db_cache invoked


@pytest.mark.asyncio
async def test_person_not_found_returns_partial_status(mocker) -> None:
    agent = PeopleFinderAgent()
    final_json = json.dumps(
        {"name": None, "title": None, "error": "no team page; no DDG hits"}
    )
    _patch_chat(
        agent,
        _llm_tool_call("db_cache", {"action": "lookup_person", "domain": "acme.io", "role": "CTO"}),
        _llm_tool_call("ddg_search", {"query": "Acme CTO"}, call_id="c2"),
        _llm_content(final_json, total_tokens=8),
    )
    _patch_registry(
        mocker,
        MCPToolResponse(status="success", data={"hit": False}, duration_ms=1),
        MCPToolResponse(status="success", data={"results": []}, duration_ms=1),
    )

    result = await agent.execute(_task())

    assert result.status == "partial"
    assert result.confidence == 0
    assert result.data is not None
    assert result.data["name"] is None
    assert result.confidence_reason == "no team page; no DDG hits"


@pytest.mark.asyncio
async def test_invalid_json_from_llm_yields_failed_status(mocker) -> None:
    """Plain prose with no extractable JSON object → status=failed."""
    agent = PeopleFinderAgent()
    _patch_chat(
        agent,
        _llm_content(
            "I found John Smith who is the CTO at Acme Corp.",
            total_tokens=6,
        ),
    )
    _patch_registry(mocker)

    result = await agent.execute(_task())

    assert result.status == "failed"
    assert "JSON" in (result.error_message or "")


@pytest.mark.asyncio
async def test_multiple_search_queries_dispatched_in_order(mocker) -> None:
    """LLM tries two distinct DDG queries before settling on a final answer."""
    agent = PeopleFinderAgent()
    final_json = json.dumps(
        {
            "name": "Priya Sharma",
            "title": "Chief Technology Officer",
            "linkedin_url": None,
            "source_url": "https://acme.io/about",
            "confidence_reason": "Listed on About page.",
        }
    )
    chat = _patch_chat(
        agent,
        _llm_tool_call("ddg_search", {"query": "Acme Corp CTO"}, call_id="c1"),
        _llm_tool_call(
            "ddg_search",
            {"query": "Acme Corp Chief Technology Officer"},
            call_id="c2",
        ),
        _llm_content(final_json, total_tokens=10),
    )
    fake_registry = _patch_registry(
        mocker,
        MCPToolResponse(status="success", data={"results": []}, duration_ms=1),
        MCPToolResponse(
            status="success",
            data={
                "results": [
                    {
                        "title": "About | Acme",
                        "url": "https://acme.io/about",
                        "snippet": "Priya Sharma, CTO",
                    }
                ]
            },
            duration_ms=1,
        ),
    )

    result = await agent.execute(_task())

    assert result.status == "success"
    assert chat.await_count == 3
    assert fake_registry.call.await_count == 2
    # Both DDG calls received in pattern order.
    queries = [c.args[1]["query"] for c in fake_registry.call.await_args_list]
    assert queries == ["Acme Corp CTO", "Acme Corp Chief Technology Officer"]
