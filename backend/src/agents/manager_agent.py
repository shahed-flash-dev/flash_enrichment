"""Manager agent — the planner.

Unlike the worker agents, the Manager does NOT use the BaseAgent
tool-calling loop. Its job is to take a natural-language request from
the user and produce a structured execution plan that the
EnrichmentService dispatches to the workers. So `execute()` is
overridden entirely; `_process_result` exists only to satisfy the ABC
and raises if called.

Plan shape (validated via `PlanStep` before returning):

    {
      "plan": [
        {"agent": "people_finder", "action": "find_person",
         "params": {"company_name": "...", "company_domain": "...", "target_role": "CTO"}},
        {"agent": "email_agent", "action": "find_email",
         "depends_on": "people_finder", "params": {"domain": "..."}}
      ],
      "summary": "Finding CTOs and their emails for all companies"
    }

Or, when the request is ambiguous:

    {"clarification": "Which role should I look for?"}

Future-but-unimplemented agents (tech_stack_agent, company_intel_agent,
product_fit_agent) stay listed in the system prompt — the
EnrichmentService reports "agent not implemented" per-lead rather than
the Manager silently swallowing the request, which gives users a clean
"capability coming soon" signal.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, ClassVar, Optional

import structlog
from pydantic import ValidationError

from src.agents.base_agent import BaseAgent
from src.llm.client import LLMError, LLMRateLimitError
from src.schemas.agent import AgentResult, AgentTask, PlanStep

logger = structlog.get_logger(__name__)


_SYSTEM_PROMPT = """\
You are an orchestration agent for a B2B data enrichment platform. \
The user gives you natural-language instructions about what data they want enriched. \
You analyse the request and create a JSON execution plan.

Available worker agents:
- people_finder — finds a person by role at a company \
(needs: company_name, company_domain, target_role)
- email_agent — finds and verifies an email for a person \
(needs: name, domain)
- tech_stack_agent — detects technologies a company uses (needs: domain) [future]
- company_intel_agent — finds company firmographics \
(needs: company_name, domain) [future]
- product_fit_agent — generates outreach angles \
(needs: all enriched data + product description) [future]

Return a JSON execution plan in this exact shape:
{
  "plan": [
    {"agent": "people_finder", "action": "find_person",
     "params": {"company_domain": "<domain>", "company_name": "<name>", "target_role": "CTO"}},
    {"agent": "email_agent", "action": "find_email",
     "depends_on": "people_finder", "params": {"domain": "<domain>"}}
  ],
  "summary": "Short human-readable summary of what this plan does."
}

Rules:
- "depends_on" means: run that agent first; the service will inject its output \
into this step's params.
- Only include agents the user actually asked for. Don't pad the plan.
- If the request is unclear, ask for clarification instead of guessing:
  {"clarification": "Which role should I look for?"}
- Output JSON only — no surrounding prose, no markdown fences.
"""


_DEFAULT_RETRY_AFTER_SECONDS = 5


def _extract_json(text: str) -> Optional[dict[str, Any]]:
    """Best-effort JSON extraction. Tries the whole text, falls back to
    the first balanced `{…}` block. Returns None on total failure."""
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\":
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(text[start : i + 1])
                    return parsed if isinstance(parsed, dict) else None
                except json.JSONDecodeError:
                    return None
    return None


class ManagerAgent(BaseAgent):
    name: ClassVar[str] = "manager"
    system_prompt: ClassVar[str] = _SYSTEM_PROMPT
    tools: ClassVar[list[str]] = []
    max_iterations: ClassVar[int] = 3  # unused — execute() is overridden

    async def execute(self, task: AgentTask) -> AgentResult:  # type: ignore[override]
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": self._build_user_message(task)},
        ]

        try:
            response = await self._call_llm_with_retry(messages)
        except LLMError as exc:
            logger.warning("manager_llm_error", error=str(exc))
            return self._failure(task, error_message=str(exc), tokens_used=0)

        tokens_used = response.usage.total_tokens

        if not response.content:
            return self._failure(
                task,
                error_message="empty LLM response",
                tokens_used=tokens_used,
            )

        parsed = _extract_json(response.content)
        if parsed is None:
            return self._failure(
                task,
                error_message="invalid JSON from LLM",
                tokens_used=tokens_used,
                raw_content=response.content,
            )

        # Clarification path — Manager refusing to plan.
        if "clarification" in parsed:
            clarification = str(parsed["clarification"])
            return AgentResult(
                task_id=task.task_id,
                agent=self.name,
                status="partial",
                data={"clarification": clarification},
                confidence=None,
                confidence_reason="awaiting user clarification",
                tokens_used=tokens_used,
                method_log=["parsed:json", "result:clarification"],
            )

        # Plan path — validate every step before returning.
        plan_raw = parsed.get("plan")
        if not isinstance(plan_raw, list):
            return self._failure(
                task,
                error_message="plan response missing 'plan' or 'clarification'",
                tokens_used=tokens_used,
                raw_content=response.content,
            )

        try:
            validated = [PlanStep.model_validate(step) for step in plan_raw]
        except ValidationError as exc:
            return self._failure(
                task,
                error_message=f"invalid plan step: {exc.errors()[0]['msg']}",
                tokens_used=tokens_used,
                raw_content=response.content,
            )

        return AgentResult(
            task_id=task.task_id,
            agent=self.name,
            status="success",
            data={
                "plan": [step.model_dump() for step in validated],
                "summary": parsed.get("summary"),
            },
            confidence=None,
            confidence_reason=None,
            tokens_used=tokens_used,
            method_log=["parsed:json", "validated:plan"],
        )

    async def _process_result(  # type: ignore[override]
        self, task: AgentTask, final_content: str
    ) -> AgentResult:
        raise NotImplementedError(
            "ManagerAgent overrides execute() — _process_result is not used"
        )

    # ── Helpers ────────────────────────────────────────────────────────

    def _build_user_message(self, task: AgentTask) -> str:
        message = task.input.get("message", "")
        columns = task.input.get("available_columns") or []
        lead_count = task.input.get("lead_count")
        parts = [f"User request: {message}"]
        if columns:
            parts.append(f"Available lead columns: {', '.join(columns)}")
        if lead_count is not None:
            parts.append(f"Number of leads: {lead_count}")
        return "\n\n".join(parts)

    async def _call_llm_with_retry(self, messages: list[dict[str, Any]]):
        """One chat completion with a single rate-limit retry."""
        try:
            return await self.client.chat_completion(
                messages=messages, model=self.model_id
            )
        except LLMRateLimitError as exc:
            wait = exc.retry_after or _DEFAULT_RETRY_AFTER_SECONDS
            logger.info("manager_rate_limit_retry", wait_seconds=wait)
            await asyncio.sleep(wait)
            return await self.client.chat_completion(
                messages=messages, model=self.model_id
            )

    def _failure(
        self,
        task: AgentTask,
        *,
        error_message: str,
        tokens_used: int,
        raw_content: Optional[str] = None,
    ) -> AgentResult:
        data = {"raw_content": raw_content[:500]} if raw_content else None
        return AgentResult(
            task_id=task.task_id,
            agent=self.name,
            status="failed",
            data=data,
            confidence=None,
            confidence_reason=None,
            tokens_used=tokens_used,
            method_log=None,
            error_message=error_message,
        )


__all__ = ["ManagerAgent"]
