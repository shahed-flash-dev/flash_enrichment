"""Alembic migration environment.

Wires Alembic to the project's `Base.metadata` and pulls the database URL
from `src.config.settings` instead of duplicating it in alembic.ini —
keeping a single source of truth for configuration.
"""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import engine_from_config, pool

from alembic import context

# Make the backend package importable when alembic is invoked from
# `backend/` (or anywhere else). `Path(__file__).resolve().parents[1]`
# points at `backend/`, which is the project's import root.
_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from src.config import settings  # noqa: E402
from src.models import Base  # noqa: E402  — registers all model tables

# Alembic config object — reads alembic.ini.
config = context.config

# Override sqlalchemy.url with our app config so we never have two URLs
# to keep in sync. `database_url_sync` is the right one here: Alembic
# is synchronous; it must use psycopg-style URLs, not asyncpg.
config.set_main_option("sqlalchemy.url", settings.database_url_sync)

# Set up Python logging from the alembic.ini file.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Target schema for autogenerate.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit migrations as SQL without connecting to a database."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live database."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
