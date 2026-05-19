"""Integration: the prompt_text migration applies and rolls back cleanly.

Downgrades one revision (dropping the three prompt_text columns), asserts
they are gone, then upgrades back to head and asserts they return — leaving
the shared session schema at head for the rest of the suite.

Alembic's env.py drives its own `asyncio.run`, so the command calls run in a
worker thread (via asyncio.to_thread) to avoid nesting event loops; the
column checks use the async engine on the test's own loop.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

_DOWN_REVISION = "e8f9a0b1c2d3"
_TABLES = ("llm_calls", "news_classifications", "asset_synthesis")


def _cfg(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


async def _has_prompt_text(database_url: str, table: str) -> bool:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns"
                    " WHERE table_name = :t AND column_name = 'prompt_text'"
                ),
                {"t": table},
            )
            return result.scalar() is not None
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("_apply_migrations")
async def test_prompt_text_migration_down_then_up(database_url: str) -> None:
    cfg = _cfg(database_url)

    for table in _TABLES:
        assert await _has_prompt_text(database_url, table)

    try:
        await asyncio.to_thread(command.downgrade, cfg, _DOWN_REVISION)
        for table in _TABLES:
            assert not await _has_prompt_text(database_url, table), (
                f"{table}.prompt_text should be dropped after downgrade"
            )
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")

    for table in _TABLES:
        assert await _has_prompt_text(database_url, table)
