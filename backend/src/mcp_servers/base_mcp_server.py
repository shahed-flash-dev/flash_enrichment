"""Abstract base class for every MCP tool server.

The contract:

- Subclasses set the four class-level attributes (`name`, `description`,
  `input_schema`, `output_schema`) and implement `_execute`.
- `_execute` does the real work and may raise — anything it raises is
  converted to a structured error response by the public `execute`.
- Callers always go through `execute(params)` — they pass either a dict
  or an already-validated `BaseModel` and get back an `MCPToolResponse`.
- Exceptions never escape `execute`. This is the most important rule in
  this file: agents call MCP servers in a loop and a single uncaught
  exception would poison the entire enrichment job.

Every call is timed with `time.perf_counter` and logged via structlog.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import ClassVar

import structlog
from pydantic import BaseModel, ValidationError

from src.schemas.common import MCPToolResponse

logger = structlog.get_logger(__name__)


class BaseMCPServer(ABC):
    """Abstract base for all MCP tool servers.

    Subclass attributes (set as class variables, not instance variables):

    - `name`: unique identifier used by the registry and by agents in
      tool-call payloads. Lowercase snake_case.
    - `description`: short human-readable summary; surfaced to the LLM
      through `get_tool_definition` so the agent knows when to call this.
    - `input_schema`: Pydantic model class describing the tool's params.
    - `output_schema`: Pydantic model class describing the tool's data.
      Instances of this class are what `_execute` returns.
    """

    name: ClassVar[str]
    description: ClassVar[str]
    input_schema: ClassVar[type[BaseModel]]
    output_schema: ClassVar[type[BaseModel]]

    @abstractmethod
    async def _execute(self, params: BaseModel) -> BaseModel:
        """Subclass-supplied implementation.

        Receives an already-validated `input_schema` instance. Returns an
        `output_schema` instance. May raise — the caller `execute` will
        catch and convert the failure to a structured response.
        """

    async def execute(self, params: dict | BaseModel) -> MCPToolResponse:
        """Public entry point. Validates, times, logs, and never raises.

        - Accepts a raw dict (validated against `input_schema`) or an
          already-built `input_schema` instance (used as-is).
        - Wraps `_execute` so any exception becomes `status="error"`.
        - Stamps every response with `duration_ms` from a monotonic clock.
        """
        started = time.perf_counter()

        # ── Step 1: input validation ────────────────────────────────────
        if isinstance(params, BaseModel):
            validated = params
        else:
            try:
                validated = self.input_schema(**params)
            except ValidationError as exc:
                duration_ms = int((time.perf_counter() - started) * 1000)
                logger.warning(
                    "mcp_invalid_input",
                    tool=self.name,
                    errors=exc.errors(),
                    duration_ms=duration_ms,
                )
                return MCPToolResponse(
                    status="error",
                    error_message=f"invalid input: {exc.errors()}",
                    cached=False,
                    duration_ms=duration_ms,
                )

        # ── Step 2: execute the subclass implementation ─────────────────
        try:
            result = await self._execute(validated)
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.info(
                "mcp_call_success",
                tool=self.name,
                duration_ms=duration_ms,
            )
            return MCPToolResponse(
                status="success",
                data=result.model_dump(),
                cached=False,
                duration_ms=duration_ms,
            )
        except Exception as exc:
            # Catch-all is intentional: nothing must escape execute().
            # Specific exceptions are the subclass's responsibility to
            # log/translate inside `_execute` if it wants finer detail.
            duration_ms = int((time.perf_counter() - started) * 1000)
            logger.error(
                "mcp_call_error",
                tool=self.name,
                error_type=type(exc).__name__,
                error=str(exc),
                duration_ms=duration_ms,
                exc_info=True,
            )
            return MCPToolResponse(
                status="error",
                error_message=f"{type(exc).__name__}: {exc}",
                cached=False,
                duration_ms=duration_ms,
            )

    def get_tool_definition(self) -> dict:
        """Return an MCP-style tool definition for agent tool-calling.

        Shape: `{name, description, input_schema}` where `input_schema`
        is a JSON Schema dict generated from the Pydantic model.
        """
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema.model_json_schema(),
        }
