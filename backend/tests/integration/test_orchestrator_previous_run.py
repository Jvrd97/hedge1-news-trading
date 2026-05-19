"""Integration: orchestrator.repo.get_previous_run — returns the most recent
orchestrator run strictly older than `current_run_id`.

Used by `run_hourly_chain` to derive the news-fetch window
(`prev_run.started_at` → `current_run.started_at`). Without `id <` strictness
the current row would self-match because `create_run` commits before the
window is computed (consilium-01).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.orchestrator.repo import create_run, get_previous_run


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_runs(test_engine: AsyncEngine) -> AsyncIterator[None]:
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM orchestrator_runs"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM orchestrator_runs"))


async def test_returns_none_when_no_prior_run(test_engine: AsyncEngine) -> None:
    async with AsyncSession(test_engine) as session:
        current_id = await create_run(session)
        result = await get_previous_run(session, current_id)
    assert result is None


async def test_returns_immediate_predecessor(test_engine: AsyncEngine) -> None:
    async with AsyncSession(test_engine) as session:
        first = await create_run(session)
        # `started_at` is set to `now(UTC)` at row creation; ensure strict
        # ordering by spacing the calls.
        await asyncio.sleep(0.01)
        second = await create_run(session)
        await asyncio.sleep(0.01)
        third = await create_run(session)

        prev_of_third = await get_previous_run(session, third)
        prev_of_second = await get_previous_run(session, second)

    assert prev_of_third is not None
    assert prev_of_third.id == second
    assert prev_of_second is not None
    assert prev_of_second.id == first


async def test_never_returns_the_current_run_itself(test_engine: AsyncEngine) -> None:
    """create_run commits the current row before run_hourly_chain queries for
    its predecessor; the query must therefore be id-strict, not just
    started_at-strict."""
    async with AsyncSession(test_engine) as session:
        only = await create_run(session)
        result = await get_previous_run(session, only)
    assert result is None
