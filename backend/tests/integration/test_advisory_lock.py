# [review:need-review] news-themes
# summary: the lock test compares against one uncontended run's Currents calls
# instead of a hard-coded two, since themes add their own queries.
"""Integration: the Postgres advisory lock serialises concurrent hourly chains.

ADR-0021 caps `hedge1-scheduler` at replicas=1, but the advisory lock inside
`run_hourly_chain` is the defense-in-depth. Two chains launched concurrently
must collapse to exactly one real run — the loser acquires nothing, logs an
INFO line, and bails before phase 1.

Boundary: testcontainers Postgres + respx-mocked Currents API. No Capital.com
creds in the test env, so phases 2 and 3 are skipped.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.orchestrator.services import run_hourly_chain
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker

CURRENTS_SEARCH_URL = "https://api.currentsapi.services/v1/search"
_EMPTY_CURRENTS = {"news": []}


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
def configured_env(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin Settings: disable `.env`, give the Currents API a key, rebuild caches."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("CURRENT_API_KEY", "test-currents-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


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
    route = respx.get(CURRENTS_SEARCH_URL).mock(
        return_value=httpx.Response(200, json=_EMPTY_CURRENTS)
    )

    # What one uncontended run asks Currents for: epic keywords plus the
    # seeded theme terms. Measured rather than hard-coded so a theme edit does
    # not break a test about locking.
    await run_hourly_chain(engine=test_engine)
    single_run_calls = route.call_count
    assert single_run_calls > 0
    route.reset()

    with caplog.at_level(logging.INFO, logger="src.orchestrator.services"):
        await asyncio.gather(
            run_hourly_chain(engine=test_engine),
            run_hourly_chain(engine=test_engine),
        )

    # Only the lock winner reaches phase 1; the loser issues no Currents call.
    assert route.call_count == single_run_calls

    # The loser bails with a single skip log.
    skipped = [r for r in caplog.records if "advisory lock held" in r.getMessage()]
    assert len(skipped) == 1
