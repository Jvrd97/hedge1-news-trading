# [review:need-review] apikeys-01
# summary: the loader logs in with resolved credentials, so a broker key
# entered in the UI works without editing .env
"""Loader: walk Capital.com marketnavigation, upsert into capital_com_epics.

Invoke from the CLI for offline / cron use:
    uv run python -m src.shared.clients.capital_com.epics

Or call `refresh_all_epics()` from in-process code (FastAPI endpoint).
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy.dialects.postgresql import insert

from src.settings.credentials import resolved_settings
from src.shared.clients.capital_com import CapitalClient
from src.shared.clients.capital_com.models import CapitalComEpic
from src.shared.db.session import get_sessionmaker

logger = logging.getLogger(__name__)


async def refresh_all_epics() -> int:
    """Fetch every epic from Capital.com marketnavigation and upsert into the
    `capital_com_epics` table. New rows seeded as `tradeable=False`; on an
    existing row only the broker-owned metadata (`name`, `asset_class`) is
    refreshed, so manual curation (`tradeable`, `keyword`, `leverage`) is
    preserved. Returns the number of epics seen during this walk.
    """
    settings = await resolved_settings()

    async with CapitalClient.create(settings) as client:
        rows = await client.get_all_epics()

    logger.info("fetched %d epics from Capital.com marketnavigation", len(rows))
    if not rows:
        return 0

    session_factory = get_sessionmaker()
    async with session_factory() as session:
        stmt = insert(CapitalComEpic).values(
            [
                {
                    "epic": row.epic,
                    "tradeable": False,
                    "name": row.name,
                    "asset_class": row.asset_class,
                }
                for row in rows
            ]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["epic"],
            set_={
                "name": stmt.excluded.name,
                "asset_class": stmt.excluded.asset_class,
            },
        )
        await session.execute(stmt)
        await session.commit()

    logger.info("upserted %d rows into capital_com_epics", len(rows))
    return len(rows)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    await refresh_all_epics()


if __name__ == "__main__":
    asyncio.run(main())
