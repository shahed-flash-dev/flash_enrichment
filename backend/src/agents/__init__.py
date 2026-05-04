"""Agents package.

Re-exports the base class and concrete agents so callers can import
straight from `src.agents`.
"""
from __future__ import annotations

from src.agents.base_agent import BaseAgent
from src.agents.email_agent import EmailAgent
from src.agents.manager_agent import ManagerAgent
from src.agents.people_finder import PeopleFinderAgent

__all__ = ["BaseAgent", "EmailAgent", "ManagerAgent", "PeopleFinderAgent"]
