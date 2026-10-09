# [review:need-review] integ-tests-misc
# summary: epics refresh backfills name/asset_class onto rows loaded before the
# columns existed; runs on pytest-asyncio's loop like its engine fixture.
"""Integration: `refresh_all_epics` upserts broker instrument names.

The 2791 epics already in the table were loaded with `on_conflict_do_nothing`,
so a name-only change must reach them on the next refresh — while manual
curation (`tradeable`, `keyword`, `leverage`) survives untouched.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.shared.clients.capital_com.epics import refresh_all_epics
from src.shared.clients.capital_com.schemas import EpicRow
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    # `refresh_all_epics` opens its own session through the process-cached
    # sessionmaker; drop whatever an earlier test cached so it targets this
    # container from this event loop.
    _clear_db_caches()
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()
    _clear_db_caches()


def _clear_db_caches() -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest_asyncio.fixture(autouse=True)
async def clean_epics(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM capital_com_epics"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM capital_com_epics"))


class _FakeClient:
    def __init__(self, rows: list[EpicRow]) -> None:
        self._rows = rows

    async def get_all_epics(self) -> list[EpicRow]:
        return self._rows

    async def __aenter__(self) -> _FakeClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


async def test_refresh_backfills_name_and_keeps_curation(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO capital_com_epics (epic, tradeable, keyword, leverage)"
                " VALUES ('BTTUSD', true, 'bittorrent', 5)"
            )
        )

    rows = [
        EpicRow(
            epic="BTTUSD",
            tradeable=False,
            name="BitTorrent",
            asset_class="CRYPTOCURRENCIES",
        ),
        EpicRow(epic="GOLD", tradeable=True, name="Gold", asset_class="COMMODITIES"),
    ]
    with patch(
        "src.shared.clients.capital_com.epics.CapitalClient"
    ) as client_cls:
        client_cls.create.return_value = _FakeClient(rows)
        seen = await refresh_all_epics()

    assert seen == 2
    async with test_engine.begin() as conn:
        result = await conn.execute(
            text(
                "SELECT epic, tradeable, keyword, leverage, name, asset_class"
                " FROM capital_com_epics ORDER BY epic"
            )
        )
        stored = {r[0]: r for r in result.all()}

    # Name/asset_class land on the pre-existing row...
    assert stored["BTTUSD"][4] == "BitTorrent"
    assert stored["BTTUSD"][5] == "CRYPTOCURRENCIES"
    # ...without clobbering the manually curated columns.
    assert stored["BTTUSD"][1] is True
    assert stored["BTTUSD"][2] == "bittorrent"
    assert stored["BTTUSD"][3] == 5
    # New rows still seed as not-tradeable, now with a name.
    assert stored["GOLD"][1] is False
    assert stored["GOLD"][4] == "Gold"
