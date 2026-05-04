"""Application settings loaded from environment variables.

Single source of truth for all runtime configuration. Every value here comes
from an environment variable (or the project `.env` file in development).
Hardcoded URLs, model IDs, credentials, and tunables are forbidden elsewhere
in the codebase — import `settings` from this module instead.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root holds the .env file. Anchoring to __file__ means the file is
# found whether the app is launched from the project root, backend/, or
# anywhere else — pydantic-settings' default cwd-relative lookup silently
# falls back to defaults when the cwd doesn't contain .env.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_ENV_FILE = _PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Typed application settings.

    Loaded from process env vars and, in development, from a `.env` file
    next to the project root. Field names map case-insensitively to env
    var names (e.g. `DATABASE_URL` → `database_url`).
    """

    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────────────
    # Default port 5434 matches docker-compose.yml (host 5434 → container 5432).
    database_url: str = Field(
        default="postgresql+asyncpg://flash:flash_dev@localhost:5434/flash_enrichment",
        description="Async DB URL used by FastAPI (asyncpg driver).",
    )
    database_url_sync: str = Field(
        default="postgresql://flash:flash_dev@localhost:5434/flash_enrichment",
        description="Sync DB URL used by Alembic for migrations.",
    )

    # ── Redis ─────────────────────────────────────────────────────────────
    # Default port 6381 matches docker-compose.yml (host 6381 → container 6379).
    redis_url: str = Field(
        default="redis://localhost:6381/0",
        description="Redis URL for the Celery broker and the hot cache layer.",
    )

    # ── OpenRouter ────────────────────────────────────────────────────────
    openrouter_api_key: str = Field(
        default="sk-or-replace-me",
        description="OpenRouter API key. Required for any LLM call.",
    )
    openrouter_base_url: str = Field(
        default="https://openrouter.ai/api/v1",
        description="OpenRouter API base URL.",
    )

    # ── Agent → Model Assignments ─────────────────────────────────────────
    # All agents read their model ID from settings, never from a literal.
    # Use OpenRouter model IDs. The sentinel "code_only" means "no LLM".
    manager_model: str = Field(default="qwen/qwen-2.5-72b-instruct")
    people_finder_model: str = Field(default="qwen/qwen-2.5-14b-instruct")
    email_agent_model: str = Field(default="qwen/qwen-2.5-3b-instruct")
    tech_stack_model: str = Field(default="code_only")
    company_intel_model: str = Field(default="qwen/qwen-2.5-14b-instruct")
    product_fit_model: str = Field(default="deepseek/deepseek-chat")
    verifier_model: str = Field(default="mistralai/mistral-large-latest")
    upgrader_model: str = Field(default="qwen/qwen-2.5-72b-instruct")

    # ── Rate Limits ───────────────────────────────────────────────────────
    ddg_search_max_per_minute: int = Field(default=20, ge=1)
    crawler_same_domain_delay_seconds: int = Field(default=2, ge=0)
    smtp_max_connections_per_minute: int = Field(default=5, ge=1)

    # ── Batch Processing ──────────────────────────────────────────────────
    enrichment_batch_size: int = Field(default=30, ge=1)
    max_concurrent_batches: int = Field(default=3, ge=1)

    # ── Cache Freshness (days) ────────────────────────────────────────────
    cache_contacts_days: int = Field(default=30, ge=1)
    cache_tech_stack_days: int = Field(default=90, ge=1)
    cache_firmographics_days: int = Field(default=180, ge=1)
    cache_search_days: int = Field(default=14, ge=1)

    # ── Application ───────────────────────────────────────────────────────
    secret_key: str = Field(
        default="change-me-in-production",
        description="HMAC/JWT signing secret. MUST be overridden in production.",
    )
    environment: Literal["development", "staging", "production"] = Field(
        default="development",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = Field(
        default="DEBUG",
    )


# Module-level singleton. Import this anywhere config is needed.
settings = Settings()
