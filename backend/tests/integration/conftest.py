# [review:need-review] selfreview-02
# summary: integration fixtures for the reports slice — an engine on the test
# database and an opt-in wipe of the tables the funnel counts.
"""Fixtures shared by the reports integration tests.

Both are opt-in. `clean_reports_db` deletes rows from the pipeline tables, so
it must never be autouse: the rest of the integration suite seeds those same
tables and would find them emptied underneath it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.integration._reports_seed import truncate_report_tables


@pytest_asyncio.fixture
async def reports_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def clean_reports_db(reports_engine: AsyncEngine) -> AsyncIterator[None]:
    """Empty the counted tables before and after, so a period holds only the seed."""
    async with reports_engine.begin() as conn:
        await truncate_report_tables(conn)
    yield
    async with reports_engine.begin() as conn:
        await truncate_report_tables(conn)
