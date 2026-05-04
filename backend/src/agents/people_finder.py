"""People Finder agent.

Locates a specific person at a company by role/title. Always asks the
db_cache first, then falls back to DDG search, web crawls, and LinkedIn
queries. Returns a normalised JSON record that the Manager can hand to
the Email Agent.

Confidence here is a coarse heuristic — the Verifier agent will refine
it with cross-source corroboration in a later sprint.
"""
from __future__ import annotations

import json
from typing import Any, ClassVar, Optional

from src.agents.base_agent import BaseAgent
from src.schemas.agent import AgentResult, AgentTask


_SYSTEM_PROMPT = """\
You are a research agent that finds people at companies based on their role or title.

Always follow this order:
1. Call db_cache (action="lookup_person", domain=<company domain>, role=<target role>) FIRST. \
If you get a cache hit, you can return that result immediately.
2. On a cache miss, search DDG for "<Company Name> <Role>" and related queries.
3. Crawl the company's team / about / leadership pages with web_crawl when DDG returns plausible URLs.
4. If you still have nothing, try DDG with "site:linkedin.com/in/" appended to find LinkedIn profiles.
5. If the requested role is ambiguous (e.g. "marketing head"), expand to common synonyms: \
CMO, VP Marketing, Head of Marketing, Marketing Director, Director of Marketing — and similarly for other roles.

Return your final answer as a single JSON object with this exact shape:
{
  "name": "Full Name" or null,
  "title": "Their Title" or null,
  "linkedin_url": "https://linkedin.com/in/..." or null,
  "source_url": "https://..." (the page that confirmed this person),
  "confidence_reason": "short explanation of where you found them"
}

If you cannot find the person, return:
{
  "name": null,
  "title": null,
  "error": "brief reason"
}

Never invent or guess names. If you are not confident, return null. \
Output JSON only — no surrounding prose, no markdown fences.
"""


def _extract_json(text: str) -> Optional[dict[str, Any]]:
    """Best-effort JSON extraction from an LLM response.

    Tries the whole text first; on failure scans for the first balanced
    `{…}` block and parses that. Returns `None` if both attempts fail.
    Strings inside the JSON are tracked so that braces inside string
    literals don't throw off the depth counter.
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


class PeopleFinderAgent(BaseAgent):
    name: ClassVar[str] = "people_finder"
    system_prompt: ClassVar[str] = _SYSTEM_PROMPT
    tools: ClassVar[list[str]] = ["db_cache", "ddg_search", "web_crawl"]
    max_iterations: ClassVar[int] = 8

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

        # No name → person was not found. The LLM's `error` (if any) is
        # preserved for the Manager / debugging.
        if parsed.get("name") is None:
            return AgentResult(
                task_id=task.task_id,
                agent=self.name,
                status="partial",
                data=parsed,
                confidence=0,
                confidence_reason=parsed.get("error"),
                method_log=["parsed:json", "result:not_found"],
            )

        confidence = self._score_confidence(parsed, task)
        return AgentResult(
            task_id=task.task_id,
            agent=self.name,
            status="success",
            data=parsed,
            confidence=confidence,
            confidence_reason=parsed.get("confidence_reason"),
            method_log=["parsed:json", "scored:source_url"],
        )

    @staticmethod
    def _score_confidence(parsed: dict[str, Any], task: AgentTask) -> int:
        """Coarse source-quality heuristic. The Verifier sharpens this."""
        source = str(parsed.get("source_url") or "").lower()
        if not source:
            return 65  # DDG snippet only, no confirming URL

        # Pull the company domain out of the task input. Accept either
        # `company_domain` or `domain` so callers can use whichever
        # field name fits their schema.
        company_domain = str(
            task.input.get("company_domain") or task.input.get("domain") or ""
        ).lower().strip()

        if company_domain and company_domain in source:
            return 90  # Confirmed on the company's own site
        if "linkedin.com" in source:
            return 80
        return 70


__all__ = ["PeopleFinderAgent"]
