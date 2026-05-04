"""Email agent.

Wraps the verify_emails MCP tool with an LLM that handles ambiguity
(name parsing edge cases, alternate domains, etc.). For most normal
inputs the LLM will simply call the tool once and pass through the
result — but routing through an agent gives us a place to put smarter
behaviour later (e.g. trying alias domains, retrying on transient
SMTP failures).

Hallucination defence: if the LLM returns an email but the
`verification_status` field doesn't match any of the canonical values
the verify_emails tool emits, we treat the result as unverified and
clamp confidence to 20.
"""
from __future__ import annotations

import json
from typing import Any, ClassVar, Optional

from src.agents.base_agent import BaseAgent
from src.schemas.agent import AgentResult, AgentTask


_SYSTEM_PROMPT = """\
You are an email verification agent. Given a person's name and company domain, \
you find their work email address.

Call the verify_emails tool exactly once with:
- name: the person's full name
- domain: the company domain

The tool generates candidate addresses (first.last@, first@, flast@, etc.), \
checks MX records, detects catch-all domains, and runs SMTP RCPT TO verification. \
It returns the best verified email, a confidence score, and a verification_status.

Return your final answer as a single JSON object with this exact shape:
{
  "email": "person@domain.com" or null,
  "confidence": <integer 0-100, copy from the tool's confidence>,
  "verification_status": "verified" | "catch_all" | "unverifiable" | "no_mx" | "all_rejected",
  "mx_provider": "google_workspace" | "microsoft_365" | ... | null,
  "method": "pattern:first.last" | "custom" | etc.
}

If the tool returns no valid email, report what it found (catch_all, all_rejected, etc.) — \
do not invent an address. Output JSON only — no prose, no markdown fences.
"""


_VALID_VERIFICATION_STATUSES = {
    "verified",
    "catch_all",
    "unverifiable",
    "no_mx",
    "all_rejected",
}

# Statuses where an email is genuinely actionable for the user. catch_all
# counts: the server accepts the address even if SMTP can't single it
# out from arbitrary other addresses on the domain.
_SUCCESS_STATUSES = {"verified", "catch_all"}

# Confidence we attribute to an email the LLM produced without proof
# the verify_emails tool was actually used. Low enough to surface as a
# yellow/red dot in the UI but non-zero (the LLM did produce something).
_HALLUCINATION_CONFIDENCE = 20


def _extract_json(text: str) -> Optional[dict[str, Any]]:
    """Best-effort JSON extraction from an LLM response.

    Tries the whole text first; on failure scans for the first balanced
    `{…}` block and parses that. Returns `None` if both attempts fail.
    """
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


class EmailAgent(BaseAgent):
    name: ClassVar[str] = "email_agent"
    system_prompt: ClassVar[str] = _SYSTEM_PROMPT
    tools: ClassVar[list[str]] = ["verify_emails"]
    max_iterations: ClassVar[int] = 3

    async def _process_result(  # type: ignore[override]
        self, task: AgentTask, final_content: str
    ) -> AgentResult:
        parsed = _extract_json(final_content)
        if parsed is None:
            return AgentResult(
                task_id=task.task_id,
                agent=self.name,
                status="failed",
                data={"raw_content": final_content[:500]},
                confidence=None,
                confidence_reason=None,
                error_message="invalid JSON from LLM",
            )

        email = parsed.get("email")
        verification_status = parsed.get("verification_status")
        confidence = _coerce_confidence(parsed.get("confidence"))

        # Hallucination defence — without a recognisable verification
        # status, we have no proof the tool was actually used. Clamp
        # the confidence and downgrade the status, regardless of what
        # the LLM claimed.
        if verification_status not in _VALID_VERIFICATION_STATUSES:
            return AgentResult(
                task_id=task.task_id,
                agent=self.name,
                status="partial",
                data=parsed,
                confidence=_HALLUCINATION_CONFIDENCE,
                confidence_reason="email returned without proven verification",
                method_log=["parsed:json", "guard:hallucination"],
            )

        if email is None:
            return AgentResult(
                task_id=task.task_id,
                agent=self.name,
                status="partial",
                data=parsed,
                confidence=confidence,
                confidence_reason=f"no email; status={verification_status}",
                method_log=["parsed:json", f"status:{verification_status}"],
            )

        if verification_status in _SUCCESS_STATUSES:
            return AgentResult(
                task_id=task.task_id,
                agent=self.name,
                status="success",
                data=parsed,
                confidence=confidence,
                confidence_reason=f"verify_emails:{verification_status}",
                method_log=["parsed:json", f"status:{verification_status}"],
            )

        # Email present but verification was inconclusive (unverifiable,
        # no_mx, all_rejected) — partial answer.
        return AgentResult(
            task_id=task.task_id,
            agent=self.name,
            status="partial",
            data=parsed,
            confidence=confidence,
            confidence_reason=f"verify_emails:{verification_status}",
            method_log=["parsed:json", f"status:{verification_status}"],
        )


def _coerce_confidence(raw: Any) -> int:
    """Clamp `raw` to a valid 0-100 int. Non-numeric → 0."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, value))


__all__ = ["EmailAgent"]
