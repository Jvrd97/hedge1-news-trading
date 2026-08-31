# [review:need-review] selfreview-05
# summary: integration tests for the report settings row — env seeding on first
# read, round-trip through save_report, and a blank model refused.
"""Integration: the settings row that names the report narrator's model.

Same shape as the consilium row, for the same reason: the operator changes the
model in the UI and the next report uses it, with no redeploy. The env value
is the default, not the source of truth.

What these lock down:
  * an empty table reads back the env default and persists it
  * a saved model wins over the default from then on
  * a blank model is refused before it can reach a provider as a model name
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from src.settings import repo
from src.settings.models import SINGLETON_ID, ReportSettings
from src.settings.repo import ReportConfig

DEFAULTS = ReportConfig(narrator_model="gpt-5.5")


@pytest_asyncio.fixture(autouse=True)
async def _no_stored_row(db_session: AsyncSession) -> AsyncIterator[None]:
    """Start from an unseeded table, so no test depends on the file's order."""
    await db_session.execute(delete(ReportSettings))
    await db_session.commit()
    yield


async def test_first_read_returns_the_env_default_and_seeds_the_row(
    db_session: AsyncSession,
) -> None:
    config = await repo.load_report(db_session, defaults=DEFAULTS)

    assert config == DEFAULTS
    row = await db_session.get(ReportSettings, SINGLETON_ID)
    assert row is not None
    assert row.narrator_model == "gpt-5.5"


async def test_a_saved_model_wins_over_the_default(db_session: AsyncSession) -> None:
    await repo.load_report(db_session, defaults=DEFAULTS)

    saved = await repo.save_report(db_session, ReportConfig(narrator_model="gpt-4o-mini"))
    reread = await repo.load_report(db_session, defaults=DEFAULTS)

    assert saved.narrator_model == "gpt-4o-mini"
    assert reread.narrator_model == "gpt-4o-mini"


async def test_saving_twice_keeps_one_row(db_session: AsyncSession) -> None:
    await repo.save_report(db_session, ReportConfig(narrator_model="one"))
    await repo.save_report(db_session, ReportConfig(narrator_model="two"))

    config = await repo.load_report(db_session, defaults=DEFAULTS)
    assert config.narrator_model == "two"


async def test_a_blank_model_is_refused(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="narrator model"):
        await repo.save_report(db_session, ReportConfig(narrator_model="   "))
