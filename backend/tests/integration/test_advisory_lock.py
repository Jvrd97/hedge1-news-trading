"""Integration: the Postgres advisory lock serialises concurrent hourly chains.

ADR-0021 caps `hedge1-scheduler` at replicas=1, but the advisory lock inside
`run_hourly_chain` is the defense-in-depth. Two chains launched concurrently
must collapse to exactly one real run — the loser acquires nothing, logs an
INFO line, and bails before phase 1.

Boundary: testcontainers Postgres + respx-mocked GDELT. No Capital.com creds
in the test env, so phases 2 and 3 are skipped.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.orchestrator.services import run_hourly_chain

GDELT_BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_EMPTY_GDELT = {"articles": []}


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))
    yield


@respx.mock
async def test_concurrent_chains_serialised_by_advisory_lock(
    test_engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    route = respx.get(GDELT_BASE_URL).mock(
        return_value=httpx.Response(200, json=_EMPTY_GDELT)
    )

    with caplog.at_level(logging.INFO, logger="src.orchestrator.services"):
        await asyncio.gather(
            run_hourly_chain(engine=test_engine),
            run_hourly_chain(engine=test_engine),
        )

    # Only the lock winner reaches phase 1 (the GDELT fetch).
    assert route.call_count == 1

    # The loser bails with a single skip log.
    skipped = [r for r in caplog.records if "advisory lock held" in r.getMessage()]
    assert len(skipped) == 1
