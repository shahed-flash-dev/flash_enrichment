"""Enrichment orchestration.

Wires the Manager → Workers flow into a single `enrich` call. Sequential
per-lead and sequential per-step within a lead. Celery-based parallel
batching is deferred to Sprint 7.

Dependency injection between agents is intentionally narrow for MVP:
the only rule today is `email_agent.depends_on == "people_finder"` →
inject `name` from the people_finder result. Each new chain (e.g.
`product_fit_agent.depends_on == "company_intel_agent"`) adds one
explicit case here. A generic resolver can come later when the pattern
across 4-5 chains makes the right abstraction obvious.

Lead status semantics:
- A lead is "successful" only if every executed plan step returned
  `status="success"` for that lead.
- A step skipped due to dependency failure counts as failed for the
  lead (recorded as a synthetic AgentResult with the failure reason).
"""
from __future__ import annotations

from typing import Any, Optional
from uuid import uuid4

import structlog

from src.agents.email_agent import EmailAgent
from src.agents.manager_agent import ManagerAgent
from src.agents.people_finder import PeopleFinderAgent
from src.schemas.agent import (
    AgentResult,
    AgentTask,
    EnrichmentJobResult,
    EnrichmentRequest,
    LeadEnrichmentResult,
    PlanStep,
)

logger = structlog.get_logger(__name__)


# Add new worker classes here as they're implemented. Plan steps that
# reference an unknown agent name produce a per-lead failure result
# rather than crashing the entire job.
AGENT_CLASSES: dict[str, type] = {
    "people_finder": PeopleFinderAgent,
    "email_agent": EmailAgent,
}


class EnrichmentService:
    """Orchestrates the full enrichment flow: Manager → Workers → Results."""

    async def enrich(
        self,
        request: EnrichmentRequest,
        leads: list[dict[str, Any]],
    ) -> EnrichmentJobResult:
        """Run the planned enrichment over `leads` and return the bundle."""
        # ── Step 1: ask the Manager for a plan ─────────────────────────
        manager_task = AgentTask(
            task_id=f"manager_{uuid4().hex[:8]}",
            agent="manager",
            action="plan_enrichment",
            input={
                "message": request.message,
                "available_columns": _columns_for(leads),
                "lead_count": len(leads),
            },
        )
        manager = ManagerAgent()
        plan_result = await manager.execute(manager_task)

        # Manager couldn't make a plan → relay clarification or hard
        # failure to the caller; no enrichment attempted.
        if plan_result.status == "partial" and plan_result.data:
            clarification = plan_result.data.get("clarification")
            if clarification:
                logger.info("enrichment_clarification_needed")
                return EnrichmentJobResult(
                    status="completed",
                    plan_summary=None,
                    clarification=str(clarification),
                    leads=[],
                    total_leads=len(leads),
                    successful=0,
                    failed=0,
                )

        if plan_result.status != "success" or not plan_result.data:
            logger.warning(
                "enrichment_planning_failed",
                error=plan_result.error_message,
            )
            return EnrichmentJobResult(
                status="failed",
                plan_summary=None,
                clarification=None,
                leads=[],
                total_leads=len(leads),
                successful=0,
                failed=len(leads),
            )

        plan_dicts = plan_result.data.get("plan") or []
        plan_summary = plan_result.data.get("summary")
        try:
            plan_steps = [PlanStep.model_validate(s) for s in plan_dicts]
        except Exception as exc:  # noqa: BLE001 — defensive; Manager already validated
            logger.warning("enrichment_plan_revalidation_failed", error=str(exc))
            return EnrichmentJobResult(
                status="failed",
                plan_summary=plan_summary,
                clarification=None,
                leads=[],
                total_leads=len(leads),
                successful=0,
                failed=len(leads),
            )

        # ── Step 2: run the plan over each lead ────────────────────────
        lead_results: list[LeadEnrichmentResult] = []
        successful = 0

        for lead_index, lead in enumerate(leads):
            per_lead = await self._run_plan_for_lead(
                lead_index, lead, plan_steps
            )
            lead_results.append(per_lead)
            if _lead_succeeded(per_lead, plan_steps):
                successful += 1

        failed = len(leads) - successful
        status = _aggregate_status(total=len(leads), successful=successful)

        return EnrichmentJobResult(
            status=status,
            plan_summary=plan_summary,
            clarification=None,
            leads=lead_results,
            total_leads=len(leads),
            successful=successful,
            failed=failed,
        )

    async def _run_plan_for_lead(
        self,
        lead_index: int,
        lead: dict[str, Any],
        plan: list[PlanStep],
    ) -> LeadEnrichmentResult:
        """Execute every step of the plan for one lead, in declared order."""
        per_step: dict[str, AgentResult] = {}

        for step in plan:
            # Dependency gating: skip if the named upstream step did not
            # produce a successful result for THIS lead.
            if step.depends_on:
                dep_result = per_step.get(step.depends_on)
                if dep_result is None or dep_result.status != "success":
                    per_step[step.agent] = _dependency_failed_result(
                        step=step, lead_index=lead_index
                    )
                    continue
                injected_params = _inject_dependency_params(
                    step=step,
                    dependency_result=dep_result,
                )
            else:
                injected_params = dict(step.params)

            agent_cls = AGENT_CLASSES.get(step.agent)
            if agent_cls is None:
                per_step[step.agent] = _unknown_agent_result(
                    step=step, lead_index=lead_index
                )
                continue

            agent_task = _build_agent_task(
                lead_index=lead_index,
                lead=lead,
                step=step,
                injected_params=injected_params,
            )
            agent = agent_cls()
            try:
                result = await agent.execute(agent_task)
            except Exception as exc:  # noqa: BLE001 — defensive
                logger.warning(
                    "agent_execute_raised",
                    agent=step.agent,
                    lead_index=lead_index,
                    error=str(exc),
                )
                result = AgentResult(
                    task_id=agent_task.task_id,
                    agent=step.agent,
                    status="failed",
                    data=None,
                    confidence=None,
                    confidence_reason=None,
                    tokens_used=None,
                    method_log=None,
                    error_message=f"agent raised: {exc}",
                )
            per_step[step.agent] = result

        return LeadEnrichmentResult(
            lead_index=lead_index,
            lead_domain=_lead_domain(lead),
            results=per_step,
        )


# ── Pure helpers ────────────────────────────────────────────────────────


def _lead_domain(lead: dict[str, Any]) -> str:
    return str(lead.get("company_domain") or lead.get("domain") or "")


def _columns_for(leads: list[dict[str, Any]]) -> list[str]:
    """Union of keys across all leads — the Manager uses this for context."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for lead in leads:
        for key in lead.keys():
            if key not in seen_set:
                seen.append(key)
                seen_set.add(key)
    return seen


def _build_agent_task(
    *,
    lead_index: int,
    lead: dict[str, Any],
    step: PlanStep,
    injected_params: dict[str, Any],
) -> AgentTask:
    """Merge lead-intrinsic fields, plan params, and injected fields."""
    domain = _lead_domain(lead)
    company_name = str(lead.get("company_name") or "")
    base_input: dict[str, Any] = {}
    if domain:
        base_input["company_domain"] = domain
        base_input["domain"] = domain
    if company_name:
        base_input["company_name"] = company_name
    # Plan params override lead intrinsics; injected params override both.
    merged = {**base_input, **dict(step.params), **injected_params}
    return AgentTask(
        task_id=f"lead{lead_index}_{step.agent}",
        agent=step.agent,
        action=step.action,
        input=merged,
    )


def _inject_dependency_params(
    *, step: PlanStep, dependency_result: AgentResult
) -> dict[str, Any]:
    """Narrow MVP injection rule.

    Only handles people_finder → email_agent today. Other depends_on
    chains pass the LLM-provided params through unchanged (the Manager
    is expected to declare them correctly).
    """
    params = dict(step.params)
    if (
        dependency_result.agent == "people_finder"
        and dependency_result.data
    ):
        name = dependency_result.data.get("name")
        if name:
            params["name"] = name
    return params


def _dependency_failed_result(
    *, step: PlanStep, lead_index: int
) -> AgentResult:
    return AgentResult(
        task_id=f"lead{lead_index}_{step.agent}",
        agent=step.agent,
        status="failed",
        data=None,
        confidence=None,
        confidence_reason=None,
        tokens_used=None,
        method_log=None,
        error_message=(
            f"dependency '{step.depends_on}' did not succeed for this lead"
        ),
    )


def _unknown_agent_result(*, step: PlanStep, lead_index: int) -> AgentResult:
    return AgentResult(
        task_id=f"lead{lead_index}_{step.agent}",
        agent=step.agent,
        status="failed",
        data=None,
        confidence=None,
        confidence_reason=None,
        tokens_used=None,
        method_log=None,
        error_message=f"agent not implemented: {step.agent}",
    )


def _lead_succeeded(
    lead_result: LeadEnrichmentResult, plan: list[PlanStep]
) -> bool:
    """A lead succeeds only if every planned agent returned status='success'."""
    if not plan:
        return True
    for step in plan:
        agent_result = lead_result.results.get(step.agent)
        if agent_result is None or agent_result.status != "success":
            return False
    return True


def _aggregate_status(
    *, total: int, successful: int
) -> str:
    if total == 0:
        return "completed"
    if successful == total:
        return "completed"
    if successful == 0:
        return "failed"
    return "partial"


__all__ = ["AGENT_CLASSES", "EnrichmentService"]
