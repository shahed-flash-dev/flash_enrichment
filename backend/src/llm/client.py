"""OpenRouter chat-completion client with tool-calling support.

OpenRouter speaks the OpenAI Chat Completions wire format. The only
material differences are:

- The base URL points at OpenRouter, not OpenAI.
- Authorization header uses an OpenRouter API key.
- An `HTTP-Referer` header is required so OpenRouter can attribute
  traffic to the calling application.

The client is intentionally small. It owns one method that matters
(`chat_completion`) plus a pure transformation (`format_tools`). It
does NOT own the tool-calling loop — that lives in `BaseAgent`. The
client just talks to the API.

Connection lifecycle: a fresh `httpx.AsyncClient` is opened per call
inside an `async with` block. Connection pooling is a Phase-2
optimisation; an LLM round-trip dominates over the TLS handshake.

`_HTTP_REFERER` is module-level. TODO(post-sprint-4): promote to
`settings`. Left here because `config.py` is off-limits in this task.
"""
from __future__ import annotations

import json
from typing import Any, Optional

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field

from src.config import settings

logger = structlog.get_logger(__name__)


# ── Tunables ────────────────────────────────────────────────────────────

# TODO(post-sprint-4): promote to src/config.py settings.
_HTTP_REFERER = "https://flash-enrichment.com"
_DEFAULT_TIMEOUT_SECONDS = 30.0


# ── Exceptions ──────────────────────────────────────────────────────────


class LLMError(Exception):
    """Any failure talking to the LLM API."""


class LLMRateLimitError(LLMError):
    """HTTP 429 from the LLM API. `retry_after` is in seconds if known."""

    def __init__(self, message: str, retry_after: Optional[int] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


# ── Response schemas ────────────────────────────────────────────────────


class LLMUsage(BaseModel):
    """Token accounting for one chat completion."""

    model_config = ConfigDict(from_attributes=True)

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LLMToolCall(BaseModel):
    """A single tool call requested by the model."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    function_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    """Normalised chat-completion response."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    content: Optional[str] = None
    tool_calls: Optional[list[LLMToolCall]] = None
    model: str
    usage: LLMUsage = Field(default_factory=LLMUsage)
    raw_response: Optional[dict[str, Any]] = None


# ── Client ──────────────────────────────────────────────────────────────


class OpenRouterClient:
    """Async client for OpenRouter chat completions with tool calling."""

    def __init__(self) -> None:
        # All config from settings. `chat_completion` opens its own
        # AsyncClient per call — no shared state to manage.
        self._api_key = settings.openrouter_api_key
        self._base_url = settings.openrouter_base_url.rstrip("/")

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        model: str,
        tools: Optional[list[dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        timeout: float = _DEFAULT_TIMEOUT_SECONDS,
    ) -> LLMResponse:
        """Call OpenRouter and return a parsed `LLMResponse`."""
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = tools

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": _HTTP_REFERER,
        }
        url = f"{self._base_url}/chat/completions"

        try:
            async with httpx.AsyncClient(timeout=timeout) as http:
                response = await http.post(url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            logger.warning("openrouter_timeout", model=model, error=str(exc))
            raise LLMError("OpenRouter timeout") from exc
        except httpx.HTTPError as exc:
            # Any other transport-level error (connect refused, DNS, etc.)
            logger.warning("openrouter_transport_error", model=model, error=str(exc))
            raise LLMError(f"OpenRouter transport error: {exc}") from exc

        if response.status_code == 429:
            retry_after = self._parse_retry_after(response)
            logger.warning(
                "openrouter_rate_limited", model=model, retry_after=retry_after
            )
            raise LLMRateLimitError(
                f"OpenRouter rate limited (retry_after={retry_after})",
                retry_after=retry_after,
            )

        if not 200 <= response.status_code < 300:
            body_text = response.text[:500]
            logger.warning(
                "openrouter_http_error",
                model=model,
                status=response.status_code,
                body=body_text,
            )
            raise LLMError(
                f"OpenRouter HTTP {response.status_code}: {body_text}"
            )

        try:
            payload = response.json()
        except json.JSONDecodeError as exc:
            logger.warning("openrouter_invalid_json", model=model)
            raise LLMError("invalid response") from exc

        return self._parse_response(payload, model)

    @staticmethod
    def _parse_retry_after(response: httpx.Response) -> Optional[int]:
        raw = response.headers.get("Retry-After") or response.headers.get(
            "retry-after"
        )
        if raw is None:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    @staticmethod
    def _parse_response(payload: dict[str, Any], requested_model: str) -> LLMResponse:
        """Map OpenAI-format JSON into `LLMResponse`."""
        try:
            choice = payload["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError) as exc:
            raise LLMError(f"invalid response: missing choices/message ({exc})") from exc

        content = message.get("content")
        raw_tool_calls = message.get("tool_calls")

        tool_calls: Optional[list[LLMToolCall]] = None
        if raw_tool_calls:
            tool_calls = []
            for tc in raw_tool_calls:
                fn = tc.get("function") or {}
                arguments_raw = fn.get("arguments", "")
                arguments: dict[str, Any]
                try:
                    parsed = json.loads(arguments_raw) if arguments_raw else {}
                    arguments = parsed if isinstance(parsed, dict) else {}
                except json.JSONDecodeError:
                    logger.warning(
                        "openrouter_tool_args_invalid_json",
                        function=fn.get("name"),
                        raw=arguments_raw[:200] if isinstance(arguments_raw, str) else None,
                    )
                    arguments = {}
                tool_calls.append(
                    LLMToolCall(
                        id=tc.get("id", ""),
                        function_name=fn.get("name", ""),
                        arguments=arguments,
                    )
                )

        usage_payload = payload.get("usage") or {}
        usage = LLMUsage(
            prompt_tokens=int(usage_payload.get("prompt_tokens", 0)),
            completion_tokens=int(usage_payload.get("completion_tokens", 0)),
            total_tokens=int(usage_payload.get("total_tokens", 0)),
        )

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            model=payload.get("model", requested_model),
            usage=usage,
            raw_response=payload,
        )

    @staticmethod
    def format_tools(mcp_definitions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Transform MCP tool defs into OpenRouter/OpenAI tool format.

        Pure function — no I/O. Input shape (from `registry.list_tools`):
        `[{"name", "description", "input_schema"}, ...]`. Output shape
        per the OpenAI tool spec: `[{"type": "function", "function":
        {"name", "description", "parameters"}}, ...]`.
        """
        return [
            {
                "type": "function",
                "function": {
                    "name": d["name"],
                    "description": d["description"],
                    "parameters": d["input_schema"],
                },
            }
            for d in mcp_definitions
        ]


__all__ = [
    "LLMError",
    "LLMRateLimitError",
    "LLMResponse",
    "LLMToolCall",
    "LLMUsage",
    "OpenRouterClient",
]
