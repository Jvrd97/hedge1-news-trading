# [review:need-review] risk-position-pct-ui
# summary: integration tests for the risk settings row — env seeding on first
# read, round-trip through save_risk, and out-of-range percentages refused.
"""Integration: the settings row holding the per-trade share of equity.

The operator moves the percentage in the UI and the next tick sizes positions
with it; the env value only seeds the row.

What these lock down:
  * an empty table reads back the env default and persists it
  * a saved percentage wins over the default from then on
  * zero, negative and above-ceiling values are refused before they can size a trade
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from src.settings import repo
from src.settings.models import SINGLETON_ID, RiskSettings
from src.settings.repo import MAX_POSITION_PCT, RiskConfig

DEFAULTS = RiskConfig(position_pct=Decimal("0.02"))


@pytest_asyncio.fixture(autouse=True)
async def _no_stored_row(db_session: AsyncSession) -> AsyncIterator[None]:
    await db_session.execute(delete(RiskSettings))
    await db_session.commit()
    yield


async def test_first_read_returns_the_env_default_and_seeds_the_row(
    db_session: AsyncSession,
) -> None:
    config = await repo.load_risk(db_session, defaults=DEFAULTS)

    assert config == DEFAULTS
    row = await db_session.get(RiskSettings, SINGLETON_ID)
    assert row is not None
    assert row.position_pct == Decimal("0.0200")


async def test_a_saved_percentage_wins_over_the_default(db_session: AsyncSession) -> None:
    await repo.load_risk(db_session, defaults=DEFAULTS)

    saved = await repo.save_risk(db_session, RiskConfig(position_pct=Decimal("0.10")))
    reread = await repo.load_risk(db_session, defaults=DEFAULTS)

    assert saved.position_pct == Decimal("0.10")
    assert reread.position_pct == Decimal("0.10")


async def test_the_ceiling_itself_is_accepted(db_session: AsyncSession) -> None:
    saved = await repo.save_risk(db_session, RiskConfig(position_pct=MAX_POSITION_PCT))

    assert saved.position_pct == MAX_POSITION_PCT == Decimal("0.25")


@pytest.mark.parametrize("bad", ["0", "-0.01", "0.2501", "1"])
async def test_out_of_range_percentage_is_refused(
    db_session: AsyncSession, bad: str
) -> None:
    with pytest.raises(ValueError, match="position"):
        await repo.save_risk(db_session, RiskConfig(position_pct=Decimal(bad)))
