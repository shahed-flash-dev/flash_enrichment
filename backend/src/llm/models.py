"""Agent → OpenRouter model ID mapping.

Every agent name we ship today is listed in `AGENT_NAMES`. The lookup
goes through this module so the agent code never references a model
literal — swapping models per env var requires no code changes.

Unknown agent names raise `ValueError`. Agent names are not user input;
an unknown name is a bug, so failing loud is correct.
"""
from __future__ import annotations

from src.config import settings


AGENT_NAMES: tuple[str, ...] = (
    "manager",
    "people_finder",
    "email_agent",
    "tech_stack",
    "company_intel",
    "product_fit",
    "verifier",
    "upgrader",
)


def get_model_for_agent(agent_name: str) -> str:
    """Return the OpenRouter model ID configured for `agent_name`."""
    mapping: dict[str, str] = {
        "manager": settings.manager_model,
        "people_finder": settings.people_finder_model,
        "email_agent": settings.email_agent_model,
        "tech_stack": settings.tech_stack_model,
        "company_intel": settings.company_intel_model,
        "product_fit": settings.product_fit_model,
        "verifier": settings.verifier_model,
        "upgrader": settings.upgrader_model,
    }
    if agent_name not in mapping:
        raise ValueError(f"unknown agent: {agent_name}")
    return mapping[agent_name]


__all__ = ["AGENT_NAMES", "get_model_for_agent"]
