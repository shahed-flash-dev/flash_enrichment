"""LLM client package.

Re-exports the public surface so callers can write
`from src.llm import OpenRouterClient, get_model_for_agent` without
reaching into submodules.
"""
from __future__ import annotations

from src.llm.client import (
    LLMError,
    LLMRateLimitError,
    LLMResponse,
    LLMToolCall,
    LLMUsage,
    OpenRouterClient,
)
from src.llm.models import AGENT_NAMES, get_model_for_agent

__all__ = [
    "AGENT_NAMES",
    "LLMError",
    "LLMRateLimitError",
    "LLMResponse",
    "LLMToolCall",
    "LLMUsage",
    "OpenRouterClient",
    "get_model_for_agent",
]
