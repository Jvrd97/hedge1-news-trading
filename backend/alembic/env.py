# [review:need-review] chat-memory
# summary: register every module's models (reports, chat included) with
# Base.metadata for autogenerate.
"""Async Alembic env. Reads DSN from `DATABASE_URL`, falls back to
`sqlalchemy.url` in alembic.ini (kept empty by default so misconfiguration
fails loudly).
"""

from __future__ import annotations

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from src.shared.db.base import Base
import alembic_postgresql_enum
import src.news.models  # noqa: F401 — register News with Base.metadata
import src.portfolio.models  # noqa: F401 — register AccountSnapshot with Base.metadata
import src.analysis.models  # noqa: F401 — register LLMCall / Signal with Base.metadata
import src.execution.models  # noqa: F401 — register TradeIntent / Trade with Base.metadata
import src.prices.models  # noqa: F401 — register Price with Base.metadata
import src.shared.clients.capital_com.models  # noqa: F401 — register CapitalComMarket with Base.metadata
import src.orchestrator.models  # noqa: F401 — register OrchestratorRun with Base.metadata
import src.settings.models  # noqa: F401 — register ConsiliumSettings with Base.metadata
import src.reports.models  # noqa: F401 — register SystemReport with Base.metadata
import src.chat.models  # noqa: F401 — register ChatMessage / ChatMemoryFact with Base.metadata

config = context.config

if config.config_file_name is not None:
    # disable_existing_loggers=False: fileConfig() otherwise disables every
    # application logger already imported (e.g. when migrations run in-process,
    # as the test suite does), silently killing app logging.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

db_url = os.getenv("DATABASE_URL") or config.get_main_option("sqlalchemy.url")
if not db_url:
    raise RuntimeError(
        "DATABASE_URL env var (or sqlalchemy.url in alembic.ini) must be set."
    )
config.set_main_option("sqlalchemy.url", db_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
