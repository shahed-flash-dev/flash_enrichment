"""Tests for the EnrichmentService.

Patches `ManagerAgent`, `PeopleFinderAgent`, `EmailAgent` at the symbols
the service module imported (so the real LLM/registry never run). Each
fake agent returns scripted `AgentResult`s per call, in order — this
lets us drive distinct outcomes for lead 1 vs lead 2.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.schemas.agent import AgentResult, AgentTask, EnrichmentRequest
from src.services.enrichment_service import EnrichmentService


# ── Test helpers ────────────────────────────────────────────────────────


def _agent_class_returning(*results: AgentResult) -> MagicMock:
    """Build a fake agent class. Calling it produces an instance whose
    `.execute(task)` returns the next scripted result on each call.

    Each instance gets its own iterator over the same script so multiple
    leads cycle through the responses in order."""
    script = list(results)
    call_index = {"i": 0}

    async def _execute(task: AgentTask) -> AgentResult:
        if call_index["i"] >= len(script):
            raise AssertionError(
                f"unexpected extra call to fake agent (script exhausted)"
            )
        result = script[call_index["i"]]
        call_index["i"] += 1
        # Stamp the task_id so callers can correlate.
        return result.model_copy(update={"task_id": task.task_id})

    cls = MagicMock()
    instance = MagicMock()
    instance.execute = AsyncMock(side_effect=_execute)
    cls.return_value = instance
    cls._instance = instance  # so tests can introspect
    return cls


def _ar(
    *,
    agent: str,
    status: str,
    data: dict[str, Any] | None = None,
    error: str | None = None,
) -> AgentResult:
    return AgentResult(
        task_id="placeholder",
        agent=agent,
        status=status,  # type: ignore[arg-type]
        data=data,
        confidence=80 if status == "success" else None,
        confidence_reason=None,
        tokens_used=10,
        method_log=None,
        error_message=error,
    )


def _manager_plan_result(plan: list[dict[str, Any]]) -> AgentResult:
    return AgentResult(
        task_id="m_x",
        agent="manager",
        status="success",
        data={"plan": plan, "summary": "test plan"},
        confidence=None,
        confidence_reason=None,
        tokens_used=20,
    )


def _manager_clarification_result(text: str) -> AgentResult:
    return AgentResult(
        task_id="m_x",
        agent="manager",
        status="partial",
        data={"clarification": text},
        confidence=None,
        confidence_reason="awaiting user clarification",
        tokens_used=12,
    )


def _patch_agents(
    mocker,
    *,
    manager_result: AgentResult,
    people_finder_results: list[AgentResult] | None = None,
    email_agent_results: list[AgentResult] | None = None,
) -> dict[str, MagicMock]:
    """Patch the three agent symbols inside the service module.

    Returns the patched class mocks so tests can assert on call counts
    and inspect the tasks passed to `execute`.
    """
    manager_cls = _agent_class_returning(manager_result)
    pf_cls = (
        _agent_class_returning(*people_finder_results)
        if people_finder_results
        else MagicMock()
    )
    ea_cls = (
        _agent_class_returning(*email_agent_results)
        if email_agent_results
        else MagicMock()
    )

    mocker.patch("src.services.enrichment_service.ManagerAgent", manager_cls)
    mocker.patch("src.services.enrichment_service.AGENT_CLASSES", {
        "people_finder": pf_cls,
        "email_agent": ea_cls,
    })
    return {"manager": manager_cls, "people_finder": pf_cls, "email_agent": ea_cls}


# ── Tests ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_full_enrichment_flow_with_dependency_injection(mocker) -> None:
    """2 leads → people_finder runs twice, email_agent runs twice with
    the people_finder name injected into its task input."""
    plan = [
        {
            "agent": "people_finder",
            "action": "find_person",
            "params": {"target_role": "CTO"},
        },
        {
            "agent": "email_agent",
            "action": "find_email",
            "depends_on": "people_finder",
            "params": {},
        },
    ]
    pf_results = [
        _ar(
            agent="people_finder",
            status="success",
            data={
                "name": "Priya Sharma",
                "title": "CTO",
                "source_url": "https://acme.io/team",
            },
        ),
        _ar(
            agent="people_finder",
            status="success",
            data={
                "name": "Bob Chen",
                "title": "CTO",
                "source_url": "https://beta.example/team",
            },
        ),
    ]
    ea_results = [
        _ar(
            agent="email_agent",
            status="success",
            data={
                "email": "priya.sharma@acme.io",
                "verification_status": "verified",
            },
        ),
        _ar(
            agent="email_agent",
            status="success",
            data={
                "email": "bob.chen@beta.example",
                "verification_status": "verified",
            },
        ),
    ]
    patched = _patch_agents(
        mocker,
        manager_result=_manager_plan_result(plan),
        people_finder_results=pf_results,
        email_agent_results=ea_results,
    )

    leads = [
        {"company_name": "Acme", "company_domain": "acme.io"},
        {"company_name": "Beta", "company_domain": "beta.example"},
    ]
    request = EnrichmentRequest(message="find CTOs and their emails")

    result = await EnrichmentService().enrich(request, leads)

    assert result.status == "completed"
    assert result.total_leads == 2
    assert result.successful == 2
    assert result.failed == 0
    assert result.plan_summary == "test plan"
    assert len(result.leads) == 2

    # Both worker classes were invoked twice (once per lead).
    pf_instance = patched["people_finder"]._instance
    ea_instance = patched["email_agent"]._instance
    assert pf_instance.execute.await_count == 2
    assert ea_instance.execute.await_count == 2

    # Verify dependency injection — email_agent's task input received
    # `name` from the corresponding people_finder result.
    ea_calls = ea_instance.execute.await_args_list
    assert ea_calls[0].args[0].input["name"] == "Priya Sharma"
    assert ea_calls[1].args[0].input["name"] == "Bob Chen"
    # Domain came from the lead intrinsics.
    assert ea_calls[0].args[0].input["domain"] == "acme.io"
    assert ea_calls[1].args[0].input["domain"] == "beta.example"


@pytest.mark.asyncio
async def test_clarification_short_circuits_no_workers_invoked(mocker) -> None:
    patched = _patch_agents(
        mocker,
        manager_result=_manager_clarification_result(
            "Which role should I look for?"
        ),
    )

    leads = [{"company_name": "Acme", "company_domain": "acme.io"}]
    request = EnrichmentRequest(message="enrich these")

    result = await EnrichmentService().enrich(request, leads)

    assert result.status == "completed"
    assert result.clarification == "Which role should I look for?"
    assert result.leads == []
    assert result.total_leads == 1
    assert result.successful == 0
    assert result.failed == 0

    # Worker classes — replaced with empty MagicMocks — were never instantiated.
    assert patched["people_finder"].call_count == 0
    assert patched["email_agent"].call_count == 0


@pytest.mark.asyncio
async def test_dependency_failure_skips_dependent_step_for_that_lead(
    mocker,
) -> None:
    """people_finder fails on lead 2 → email_agent skipped for lead 2,
    recorded as a synthetic dependency-failed result. Lead 1 succeeds."""
    plan = [
        {
            "agent": "people_finder",
            "action": "find_person",
            "params": {"target_role": "CTO"},
        },
        {
            "agent": "email_agent",
            "action": "find_email",
            "depends_on": "people_finder",
            "params": {},
        },
    ]
    pf_results = [
        _ar(
            agent="people_finder",
            status="success",
            data={"name": "Priya Sharma", "source_url": "https://acme.io/team"},
        ),
        _ar(
            agent="people_finder",
            status="failed",
            error="not found",
        ),
    ]
    # Only ONE email_agent call expected (for lead 1). Lead 2 is gated.
    ea_results = [
        _ar(
            agent="email_agent",
            status="success",
            data={
                "email": "priya.sharma@acme.io",
                "verification_status": "verified",
            },
        ),
    ]
    patched = _patch_agents(
        mocker,
        manager_result=_manager_plan_result(plan),
        people_finder_results=pf_results,
        email_agent_results=ea_results,
    )

    leads = [
        {"company_name": "Acme", "company_domain": "acme.io"},
        {"company_name": "Beta", "company_domain": "beta.example"},
    ]
    request = EnrichmentRequest(message="find CTOs and their emails")

    result = await EnrichmentService().enrich(request, leads)

    assert result.status == "partial"
    assert result.total_leads == 2
    assert result.successful == 1
    assert result.failed == 1

    # Lead 2's email_agent step is a synthetic failure with the
    # dependency-failed message, not a real call.
    lead2 = result.leads[1]
    ea_result = lead2.results["email_agent"]
    assert ea_result.status == "failed"
    assert "dependency 'people_finder'" in (ea_result.error_message or "")

    # email_agent was only invoked once (for lead 1).
    ea_instance = patched["email_agent"]._instance
    assert ea_instance.execute.await_count == 1


@pytest.mark.asyncio
async def test_empty_leads_list_returns_completed_with_zero_results(
    mocker,
) -> None:
    plan = [
        {
            "agent": "people_finder",
            "action": "find_person",
            "params": {"target_role": "CTO"},
        }
    ]
    patched = _patch_agents(
        mocker, manager_result=_manager_plan_result(plan)
    )

    request = EnrichmentRequest(message="find CTOs")
    result = await EnrichmentService().enrich(request, leads=[])

    assert result.status == "completed"
    assert result.total_leads == 0
    assert result.successful == 0
    assert result.failed == 0
    assert result.leads == []
    assert result.plan_summary == "test plan"

    # Manager was still consulted (so callers see the plan summary)
    # but no workers ran.
    assert patched["manager"].call_count == 1
    # Worker classes — still empty MagicMocks — never instantiated.
    pf = patched["people_finder"]
    ea = patched["email_agent"]
    assert pf.call_count == 0
    assert ea.call_count == 0
