"""Abstract base for all AI agents.

The base class owns the tool-calling loop. Subclasses supply:

- `name` / `system_prompt` / `tools` (class vars)
- `_process_result(task, final_content) -> AgentResult` (parse the
  LLM's final text into a structured result)

The loop:

1. Build messages: `[system, user(task)]`.
2. Look up tool definitions for `self.tools` from the MCP registry,
   format them for OpenRouter.
3. Call the LLM. If the response carries `tool_calls`, append the
   assistant message AND each tool result to the conversation, then
   loop. If the response carries `content` only, hand off to
   `_process_result` and return.
4. Cap iterations at `max_iterations`. Rate-limit retries don't count
   against the budget — they're transient infrastructure failures.

Tool-execution errors are NOT fatal. A `MCPToolResponse(status="error",
…)` is dumped to JSON and fed back as the tool result; the LLM sees
the error and can retry, switch tools, or give up gracefully.

method_log is constructed by the base class (one entry per tool call,
`f"{tool}:{status}"`) and prepended to whatever the subclass adds in
`_process_result` — chronologically, the tools ran first, then the
agent interpreted the results.
"""
from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from typing import Any, ClassVar

import structlog

from src.llm import (
    LLMError,
    LLMRateLimitError,
    LLMResponse,
    OpenRouterClient,
    get_model_for_agent,
)
from src.schemas.agent import AgentResult, AgentTask

logger = structlog.get_logger(__name__)


_DEFAULT_RETRY_AFTER_SECONDS = 5


class BaseAgent(ABC):
    """Abstract base for all AI agents."""

    name: ClassVar[str]
    system_prompt: ClassVar[str]
    tools: ClassVar[list[str]] = []
    max_iterations: ClassVar[int] = 10

    def __init__(self) -> None:
        self.client = OpenRouterClient()
        self.model_id = get_model_for_agent(self.name)

    # ── Subclass contract ──────────────────────────────────────────────

    @abstractmethod
    async def _process_result(
        self, task: AgentTask, final_content: str
    ) -> AgentResult:
        """Parse the LLM's final text response into an `AgentResult`.

        The base class will overwrite `tokens_used` and prepend the
        tool-call entries to `method_log` after this returns — the
        subclass owns interpretation, the base owns accounting.
        """

    # ── Public entry point ─────────────────────────────────────────────

    async def execute(self, task: AgentTask) -> AgentResult:
        """Run the tool-calling loop for `task`."""
        # Lazy registry import — same pattern as ddg_search/email_verifier;
        # avoids any chance of an import cycle at package-load time.
        from src.mcp_servers import registry

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": self._build_user_message(task)},
        ]
        tool_defs = self._build_tool_definitions(registry)

        total_tokens = 0
        tool_method_log: list[str] = []

        for iteration in range(1, self.max_iterations + 1):
            try:
                response = await self._call_llm_with_retry(messages, tool_defs)
            except LLMError as exc:
                logger.warning(
                    "agent_llm_error",
                    agent=self.name,
                    iteration=iteration,
                    error=str(exc),
                )
                return self._failure(
                    task,
                    error_message=str(exc),
                    tokens_used=total_tokens,
                    method_log=tool_method_log,
                )

            total_tokens += response.usage.total_tokens
            logger.info(
                "agent_iteration",
                agent=self.name,
                iteration=iteration,
                tool_calls=len(response.tool_calls or []),
                tokens=response.usage.total_tokens,
            )

            # Final answer path: content only.
            if not response.tool_calls and response.content is not None:
                result = await self._process_result(task, response.content)
                result.tokens_used = total_tokens
                result.method_log = tool_method_log + (result.method_log or [])
                return result

            # Broken state: neither content nor tool_calls. Don't loop
            # waiting for the model to self-correct.
            if not response.tool_calls:
                logger.warning(
                    "agent_empty_response", agent=self.name, iteration=iteration
                )
                return self._failure(
                    task,
                    error_message="empty LLM response",
                    tokens_used=total_tokens,
                    method_log=tool_method_log,
                )

            # Tool-call path: append the assistant message exactly as
            # the API expects, then dispatch each call and append its
            # result. Order matters — the API rejects tool messages
            # without a preceding assistant tool_calls message that
            # carries matching tool_call_ids.
            messages.append(self._serialise_assistant_tool_calls(response))

            for tc in response.tool_calls:
                mcp_response = await registry.call(tc.function_name, tc.arguments)
                tool_method_log.append(f"{tc.function_name}:{mcp_response.status}")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(mcp_response.model_dump()),
                    }
                )

        # Loop exited via exhaustion — last iteration still wanted tools.
        logger.warning(
            "agent_max_iterations_exceeded",
            agent=self.name,
            max_iterations=self.max_iterations,
        )
        return self._failure(
            task,
            error_message=(
                f"max iterations exceeded ({self.max_iterations})"
            ),
            tokens_used=total_tokens,
            method_log=tool_method_log,
        )

    # ── Helpers ────────────────────────────────────────────────────────

    def _build_user_message(self, task: AgentTask) -> str:
        return (
            f"Task ID: {task.task_id}\n"
            f"Action: {task.action}\n\n"
            f"Input:\n{json.dumps(task.input, indent=2)}"
        )

    def _build_tool_definitions(self, registry) -> list[dict[str, Any]]:
        if not self.tools:
            return []
        defs = [registry.get(name).get_tool_definition() for name in self.tools]
        return self.client.format_tools(defs)

    async def _call_llm_with_retry(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        """One LLM call with a single rate-limit retry."""
        try:
            return await self.client.chat_completion(
                messages=messages, model=self.model_id, tools=tools or None
            )
        except LLMRateLimitError as exc:
            wait = exc.retry_after or _DEFAULT_RETRY_AFTER_SECONDS
            logger.info(
                "agent_rate_limit_retry",
                agent=self.name,
                wait_seconds=wait,
            )
            await asyncio.sleep(wait)
            # Single retry — if it raises again, propagate.
            return await self.client.chat_completion(
                messages=messages, model=self.model_id, tools=tools or None
            )

    @staticmethod
    def _serialise_assistant_tool_calls(response: LLMResponse) -> dict[str, Any]:
        """Build the assistant message that precedes the tool results.

        Per the OpenAI/OpenRouter spec, this message must include the
        tool_calls field with arguments serialised back to JSON strings
        (the response parsed them into dicts; the API wants strings).
        """
        return {
            "role": "assistant",
            "content": response.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function_name,
                        "arguments": json.dumps(tc.arguments),
                    },
                }
                for tc in (response.tool_calls or [])
            ],
        }

    def _failure(
        self,
        task: AgentTask,
        *,
        error_message: str,
        tokens_used: int,
        method_log: list[str],
    ) -> AgentResult:
        return AgentResult(
            task_id=task.task_id,
            agent=self.name,
            status="failed",
            data={},
            confidence=None,
            confidence_reason=None,
            tokens_used=tokens_used,
            method_log=list(method_log),
            error_message=error_message,
        )


__all__ = ["BaseAgent"]
