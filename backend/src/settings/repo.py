# [review:need-review] consilium-runtime-settings
# summary: read/write the single consilium_settings row, seeding it from env
# defaults on first read.
"""Persistence for the runtime consilium configuration.

`load()` is the only reader the pipeline needs: it returns the stored row, or
seeds one from the env defaults when the table is still empty, so a fresh
deployment behaves exactly like it did before the settings UI existed.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.settings.models import SINGLETON_ID, ConsiliumSettings

# Effort levels the Claude CLI accepts for `--effort`; None means "omit the
# flag". Anything outside this set is rejected before it reaches the CLI.
EFFORT_LEVELS: tuple[str, ...] = ("low", "medium", "high", "xhigh", "max")


@dataclass(frozen=True, slots=True)
class SeatConfig:
    """One consilium seat: which model answers and how hard it thinks."""

    model: str
    effort: str | None = None


@dataclass(frozen=True, slots=True)
class ConsiliumConfig:
    coordinator: SeatConfig
    analyst: SeatConfig
    critic: SeatConfig


async def load(
    session: AsyncSession,
    *,
    defaults: ConsiliumConfig,
) -> ConsiliumConfig:
    """Stored configuration, seeded from `defaults` when the row is missing."""
    row = await session.get(ConsiliumSettings, SINGLETON_ID)
    if row is None:
        row = ConsiliumSettings(
            id=SINGLETON_ID,
            coordinator_model=defaults.coordinator.model,
            analyst_model=defaults.analyst.model,
            critic_model=defaults.critic.model,
            coordinator_effort=defaults.coordinator.effort,
            analyst_effort=defaults.analyst.effort,
            critic_effort=defaults.critic.effort,
        )
        session.add(row)
        await session.commit()
        return defaults
    return _to_config(row)


async def save(session: AsyncSession, config: ConsiliumConfig) -> ConsiliumConfig:
    """Upsert the single row and return what is now stored."""
    for seat in (config.coordinator, config.analyst, config.critic):
        if seat.effort is not None and seat.effort not in EFFORT_LEVELS:
            raise ValueError(f"unknown effort level: {seat.effort!r}")

    row = await session.get(ConsiliumSettings, SINGLETON_ID)
    if row is None:
        row = ConsiliumSettings(id=SINGLETON_ID)
        session.add(row)
    row.coordinator_model = config.coordinator.model
    row.analyst_model = config.analyst.model
    row.critic_model = config.critic.model
    row.coordinator_effort = config.coordinator.effort
    row.analyst_effort = config.analyst.effort
    row.critic_effort = config.critic.effort
    await session.commit()

    stored = (
        await session.execute(select(ConsiliumSettings).where(ConsiliumSettings.id == SINGLETON_ID))
    ).scalar_one()
    return _to_config(stored)


def _to_config(row: ConsiliumSettings) -> ConsiliumConfig:
    return ConsiliumConfig(
        coordinator=SeatConfig(row.coordinator_model, row.coordinator_effort),
        analyst=SeatConfig(row.analyst_model, row.analyst_effort),
        critic=SeatConfig(row.critic_model, row.critic_effort),
    )
