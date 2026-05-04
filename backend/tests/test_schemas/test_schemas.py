"""Pydantic schema validation tests.

Schemas are pure data — these tests verify the *contract* (required
fields, value bounds, literal sets) rather than any runtime behaviour.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.schemas.agent import (
    AgentResult,
    AgentTask,
    EnrichmentProgress,
    EnrichmentRequest,
)
from src.schemas.common import (
    ConfidenceScore,
    MCPToolCall,
    MCPToolResponse,
    PaginatedResponse,
)


# ── AgentTask ─────────────────────────────────────────────────────────────


def test_agent_task_validates_with_all_fields() -> None:
    """A fully-specified AgentTask round-trips through validation cleanly."""
    task = AgentTask(
        task_id="t_abc",
        agent="people_finder",
        action="find_person",
        input={"company_domain": "acmecorp.com", "target_role": "CTO"},
        instruction_version=12,
        priority="high",
    )

    assert task.task_id == "t_abc"
    assert task.priority == "high"
    assert task.instruction_version == 12


def test_agent_task_uses_default_priority_normal() -> None:
    """Omitting `priority` falls back to the spec's default of 'normal'."""
    task = AgentTask(task_id="t1", agent="a", action="x", input={})

    assert task.priority == "normal"


@pytest.mark.parametrize("missing_field", ["task_id", "agent", "action", "input"])
def test_agent_task_rejects_missing_required_fields(missing_field: str) -> None:
    """Each of the four required fields raises ValidationError when omitted."""
    payload = {
        "task_id": "t1",
        "agent": "a",
        "action": "x",
        "input": {},
    }
    payload.pop(missing_field)

    with pytest.raises(ValidationError) as exc_info:
        AgentTask(**payload)

    # Error mentions the missing field (Pydantic surfaces it in `loc`).
    assert any(missing_field in str(e["loc"]) for e in exc_info.value.errors())


# ── AgentResult ───────────────────────────────────────────────────────────


def test_agent_result_rejects_confidence_above_100() -> None:
    """Confidence is bounded at 100 by the Annotated Field constraint."""
    with pytest.raises(ValidationError):
        AgentResult(task_id="t1", agent="a", status="success", confidence=101)


def test_agent_result_rejects_confidence_below_0() -> None:
    """Confidence is bounded at 0 by the Annotated Field constraint."""
    with pytest.raises(ValidationError):
        AgentResult(task_id="t1", agent="a", status="success", confidence=-1)


def test_agent_result_accepts_confidence_none() -> None:
    """Confidence is optional — None is a valid value (e.g. failed task)."""
    result = AgentResult(task_id="t1", agent="a", status="failed", confidence=None)

    assert result.confidence is None
    assert result.status == "failed"


def test_agent_result_accepts_confidence_at_boundaries() -> None:
    """0 and 100 are inclusive bounds (`ge=0, le=100`)."""
    low = AgentResult(task_id="t1", agent="a", status="success", confidence=0)
    high = AgentResult(task_id="t2", agent="a", status="success", confidence=100)

    assert low.confidence == 0
    assert high.confidence == 100


# ── MCPToolResponse ───────────────────────────────────────────────────────


def test_mcp_tool_response_accepts_minimal_fields() -> None:
    """`status` is the only required field; everything else has a default."""
    response = MCPToolResponse(status="success")

    assert response.status == "success"
    assert response.data is None
    assert response.error_message is None
    assert response.cached is False  # spec-mandated default
    assert response.duration_ms is None


def test_mcp_tool_response_rejects_unknown_status() -> None:
    """Status must be one of the two literals — no free-form strings."""
    with pytest.raises(ValidationError):
        MCPToolResponse(status="weird")  # type: ignore[arg-type]


# ── EnrichmentProgress ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "status", ["queued", "processing", "completed", "failed"]
)
def test_enrichment_progress_validates_all_status_literals(status: str) -> None:
    """Every status literal listed in the spec is accepted."""
    progress = EnrichmentProgress(
        job_id="j1",
        total_leads=10,
        completed=0,
        failed=0,
        current_batch=0,
        total_batches=1,
        status=status,  # type: ignore[arg-type]
    )

    assert progress.status == status


def test_enrichment_progress_rejects_unknown_status() -> None:
    """Status outside the literal set is a validation error."""
    with pytest.raises(ValidationError):
        EnrichmentProgress(
            job_id="j1",
            total_leads=10,
            completed=0,
            failed=0,
            current_batch=0,
            total_batches=1,
            status="paused",  # type: ignore[arg-type]
        )


# ── ConfidenceScore ───────────────────────────────────────────────────────


def test_confidence_score_rejects_score_above_100() -> None:
    """ConfidenceScore.score is bounded at 100."""
    with pytest.raises(ValidationError):
        ConfidenceScore(score=101, reason="r", method="m")


def test_confidence_score_rejects_score_below_0() -> None:
    """ConfidenceScore.score is bounded at 0."""
    with pytest.raises(ValidationError):
        ConfidenceScore(score=-1, reason="r", method="m")


# ── EnrichmentRequest + MCPToolCall + PaginatedResponse (smoke) ──────────


def test_enrichment_request_accepts_message_only() -> None:
    """`lead_ids` is optional — None means 'enrich every uploaded row'."""
    req = EnrichmentRequest(message="find CTOs at all my leads")

    assert req.message.startswith("find CTOs")
    assert req.lead_ids is None


def test_mcp_tool_call_requires_tool_and_params() -> None:
    """MCPToolCall has no defaults — both fields are required."""
    call = MCPToolCall(tool="ddg_search", params={"query": "Acme"})
    assert call.tool == "ddg_search"
    assert call.params == {"query": "Acme"}

    with pytest.raises(ValidationError):
        MCPToolCall(tool="ddg_search")  # type: ignore[call-arg]


def test_paginated_response_is_generic_over_item_type() -> None:
    """PaginatedResponse[T] preserves the item type at runtime."""
    page = PaginatedResponse[int](items=[1, 2, 3], total=3, page=1, per_page=10)

    assert page.items == [1, 2, 3]
    assert page.total == 3
