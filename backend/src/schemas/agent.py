"""Schemas for agent-to-agent and user-to-system communication.

The Manager agent translates user natural language into `AgentTask`
payloads, dispatches them to worker agents, and receives `AgentResult`
payloads back. The user-facing surface (`EnrichmentRequest`,
`EnrichmentProgress`) is the contract between the FastAPI layer and the
job orchestrator.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class AgentTask(BaseModel):
    """A unit of work dispatched from the Manager to a worker agent."""

    model_config = ConfigDict(from_attributes=True)

    task_id: str
    agent: str
    action: str
    input: dict[str, Any]
    instruction_version: Optional[int] = None
    priority: Literal["low", "normal", "high"] = "normal"


class AgentResult(BaseModel):
    """A worker agent's reply to a single `AgentTask`."""

    model_config = ConfigDict(from_attributes=True)

    task_id: str
    agent: str
    status: Literal["success", "partial", "failed"]
    data: Optional[dict[str, Any]] = None
    confidence: Annotated[Optional[int], Field(ge=0, le=100)] = None
    confidence_reason: Optional[str] = None
    tokens_used: Optional[int] = None
    method_log: Optional[list[str]] = None
    error_message: Optional[str] = None


class EnrichmentRequest(BaseModel):
    """A user-facing request to start (or extend) an enrichment job.

    `lead_ids` is None when the user wants every uploaded row processed;
    pass a list of ids to constrain the job to specific rows.
    """

    model_config = ConfigDict(from_attributes=True)

    message: str
    lead_ids: Optional[list[int]] = None


class EnrichmentProgress(BaseModel):
    """Snapshot of in-flight job state for the progress endpoint / WS."""

    model_config = ConfigDict(from_attributes=True)

    job_id: str
    total_leads: int
    completed: int
    failed: int
    current_batch: int
    total_batches: int
    eta_seconds: Optional[int] = None
    status: Literal["queued", "processing", "completed", "failed"]


class PlanStep(BaseModel):
    """One step in the Manager's execution plan.

    `depends_on` names another step's `agent`; when present, the
    EnrichmentService runs that step first and may inject specific
    fields from its result into this step's `params`.
    """

    model_config = ConfigDict(from_attributes=True)

    agent: str
    action: str
    params: dict[str, Any] = Field(default_factory=dict)
    depends_on: Optional[str] = None


class LeadEnrichmentResult(BaseModel):
    """Per-lead bundle of agent results from a single enrichment job."""

    model_config = ConfigDict(from_attributes=True)

    lead_index: int
    lead_domain: str
    results: dict[str, AgentResult]


class EnrichmentJobResult(BaseModel):
    """Final shape returned by `EnrichmentService.enrich`.

    `status` reports whether the *service* finished cleanly:
    - "completed": every lead succeeded, OR the Manager asked for
      clarification and no enrichment was attempted (clarification set).
    - "partial": some leads succeeded and some failed mid-flight.
    - "failed": every lead failed.

    `clarification` carries the Manager's question back to the user
    when the request was ambiguous.
    """

    model_config = ConfigDict(from_attributes=True)

    status: Literal["completed", "partial", "failed"]
    plan_summary: Optional[str] = None
    clarification: Optional[str] = None
    leads: list[LeadEnrichmentResult] = Field(default_factory=list)
    total_leads: int
    successful: int
    failed: int
