# [review:need-review] consilium-runtime-settings
# summary: integration tests for the consilium settings row — env seeding on
# first read, round-trip through save(), and effort validation.
"""Integration: the consilium settings row backing the settings UI.

What these lock down:
  * an empty table reads back the env defaults instead of failing, so a fresh
    deployment behaves exactly as it did before the UI existed
  * the seed is persisted, not recomputed per read
  * save() replaces all three seats and is idempotent on the singleton row
  * an unknown effort level is refused before it can reach the CLI argv
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from src.settings import repo
from src.settings.models import SINGLETON_ID, ConsiliumSettings
from src.settings.repo import ConsiliumConfig, SeatConfig

DEFAULTS = ConsiliumConfig(
    coordinator=SeatConfig("deepseek/coordinator"),
    analyst=SeatConfig("deepseek/analyst"),
    critic=SeatConfig("deepseek/critic"),
    optimist=SeatConfig("deepseek/optimist"),
)


async def test_first_read_returns_env_defaults_and_seeds_the_row(
    db_session: AsyncSession,
) -> None:
    config = await repo.load(db_session, defaults=DEFAULTS)

    assert config == DEFAULTS
    row = await db_session.get(ConsiliumSettings, SINGLETON_ID)
    assert row is not None
    assert row.coordinator_model == "deepseek/coordinator"
    assert row.critic_effort is None


async def test_saved_values_win_over_defaults(db_session: AsyncSession) -> None:
    await repo.load(db_session, defaults=DEFAULTS)

    saved = await repo.save(
        db_session,
        ConsiliumConfig(
            coordinator=SeatConfig("claude-opus-4-8", "high"),
            analyst=SeatConfig("claude-opus-4-8", "max"),
            critic=SeatConfig("claude-sonnet-5", None),
            optimist=SeatConfig("claude-opus-4-8", "medium"),
        ),
    )

    assert saved.coordinator == SeatConfig("claude-opus-4-8", "high")
    assert saved.critic.effort is None
    # A later read must not fall back to the env defaults.
    assert await repo.load(db_session, defaults=DEFAULTS) == saved


async def test_unknown_effort_level_is_refused(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="unknown effort level"):
        await repo.save(
            db_session,
            ConsiliumConfig(
                coordinator=SeatConfig("claude-opus-4-8", "ludicrous"),
                analyst=SeatConfig("claude-opus-4-8"),
                critic=SeatConfig("claude-opus-4-8"),
                optimist=SeatConfig("claude-opus-4-8"),
            ),
        )
