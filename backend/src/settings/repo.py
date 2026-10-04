# [review:need-review] selfreview-05
# summary: persistence for runtime settings — the consilium and report-narrator
# singletons plus the job_schedules rows the scheduler reads and the UI edits.
"""Persistence for the runtime configuration the UI edits.

Three shapes share this module because they share a habit: the row is the
source of truth at run time, and reading it is cheap enough to do on every
tick.

`load()` is the only consilium reader the pipeline needs, and `load_report()`
its counterpart for the report narrator — each returns the stored row, or
seeds one from the env defaults when the table is still empty, so a fresh
deployment behaves exactly like it did before the settings UI existed.
`list_schedules()` needs no such fallback: those rows are seeded by the
migration.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.scheduler.schedules import JobSchedule, validate
from src.settings.models import (
    SINGLETON_ID,
    ConsiliumSettings,
    JobScheduleRow,
    ReportSettings,
    RiskSettings,
)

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
    optimist: SeatConfig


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
            optimist_model=defaults.optimist.model,
            coordinator_effort=defaults.coordinator.effort,
            analyst_effort=defaults.analyst.effort,
            critic_effort=defaults.critic.effort,
            optimist_effort=defaults.optimist.effort,
        )
        session.add(row)
        await session.commit()
        return defaults
    return _to_config(row)


async def save(session: AsyncSession, config: ConsiliumConfig) -> ConsiliumConfig:
    """Upsert the single row and return what is now stored."""
    for seat in (config.coordinator, config.analyst, config.critic, config.optimist):
        if seat.effort is not None and seat.effort not in EFFORT_LEVELS:
            raise ValueError(f"unknown effort level: {seat.effort!r}")

    row = await session.get(ConsiliumSettings, SINGLETON_ID)
    if row is None:
        row = ConsiliumSettings(id=SINGLETON_ID)
        session.add(row)
    row.coordinator_model = config.coordinator.model
    row.analyst_model = config.analyst.model
    row.critic_model = config.critic.model
    row.optimist_model = config.optimist.model
    row.coordinator_effort = config.coordinator.effort
    row.analyst_effort = config.analyst.effort
    row.critic_effort = config.critic.effort
    row.optimist_effort = config.optimist.effort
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
        optimist=SeatConfig(row.optimist_model, row.optimist_effort),
    )


@dataclass(frozen=True, slots=True)
class ReportConfig:
    """Which model writes the narrative over a report's metrics."""

    narrator_model: str


async def load_report(
    session: AsyncSession,
    *,
    defaults: ReportConfig,
) -> ReportConfig:
    """Stored report configuration, seeded from `defaults` when absent."""
    row = await session.get(ReportSettings, SINGLETON_ID)
    if row is None:
        session.add(
            ReportSettings(id=SINGLETON_ID, narrator_model=defaults.narrator_model)
        )
        await session.commit()
        return defaults
    return ReportConfig(narrator_model=row.narrator_model)


async def save_report(session: AsyncSession, config: ReportConfig) -> ReportConfig:
    """Upsert the single row and return what is now stored.

    A blank name is refused here rather than at the provider: an empty model
    reaches the API as a 400 hours later, on the evening the report was due.
    """
    model = config.narrator_model.strip()
    if not model:
        raise ValueError("narrator model must not be blank")

    row = await session.get(ReportSettings, SINGLETON_ID)
    if row is None:
        row = ReportSettings(id=SINGLETON_ID, narrator_model=model)
        session.add(row)
    else:
        row.narrator_model = model
    row.updated_at = datetime.now(UTC)
    await session.commit()

    stored = (
        await session.execute(select(ReportSettings).where(ReportSettings.id == SINGLETON_ID))
    ).scalar_one()
    return ReportConfig(narrator_model=stored.narrator_model)


# Ceiling on the per-trade share of equity. A typo in the UI (20 for 2.0) must
# not size a trade at the whole account; the dashboard enforces the same bound.
MAX_POSITION_PCT = Decimal("0.25")


@dataclass(frozen=True, slots=True)
class RiskConfig:
    """Fraction of equity one trade may commit (0.02 = 2%)."""

    position_pct: Decimal


def _check_position_pct(value: Decimal) -> None:
    if not Decimal(0) < value <= MAX_POSITION_PCT:
        raise ValueError(
            f"position share must be above 0 and at most {MAX_POSITION_PCT} of equity"
        )


async def load_risk(session: AsyncSession, *, defaults: RiskConfig) -> RiskConfig:
    """Stored risk configuration, seeded from `defaults` when absent."""
    row = await session.get(RiskSettings, SINGLETON_ID)
    if row is None:
        session.add(RiskSettings(id=SINGLETON_ID, position_pct=defaults.position_pct))
        await session.commit()
        return defaults
    return RiskConfig(position_pct=row.position_pct)


async def save_risk(session: AsyncSession, config: RiskConfig) -> RiskConfig:
    """Upsert the single row and return what is now stored."""
    _check_position_pct(config.position_pct)

    row = await session.get(RiskSettings, SINGLETON_ID)
    if row is None:
        row = RiskSettings(id=SINGLETON_ID, position_pct=config.position_pct)
        session.add(row)
    else:
        row.position_pct = config.position_pct
    row.updated_at = datetime.now(UTC)
    await session.commit()

    stored = (
        await session.execute(select(RiskSettings).where(RiskSettings.id == SINGLETON_ID))
    ).scalar_one()
    return RiskConfig(position_pct=stored.position_pct)


async def list_schedules(session: AsyncSession) -> list[JobSchedule]:
    """Every job schedule, ordered by name so the UI list never reshuffles."""
    rows = (
        await session.execute(select(JobScheduleRow).order_by(JobScheduleRow.job_name))
    ).scalars()
    return [_to_schedule(row) for row in rows]


async def update_schedule(
    session: AsyncSession,
    job_name: str,
    *,
    cron_expr: str,
    timezone: str,
    enabled: bool,
) -> JobSchedule | None:
    """Rewrite one schedule; `None` when no such job exists.

    Validation runs before the write so an unparseable expression can never
    reach the scheduler loop. Rows are seeded by the migration and jobs need a
    handler in code, so an unknown name is a caller error, not a row to create.
    """
    validate(cron_expr, timezone)

    row = await session.get(JobScheduleRow, job_name)
    if row is None:
        return None
    row.cron_expr = cron_expr
    row.timezone = timezone
    row.enabled = enabled
    row.updated_at = datetime.now(UTC)
    await session.commit()

    stored = (
        await session.execute(
            select(JobScheduleRow).where(JobScheduleRow.job_name == job_name)
        )
    ).scalar_one()
    return _to_schedule(stored)


async def record_run(session: AsyncSession, job_name: str, fire_at: datetime) -> None:
    """Stamp the slot a job just fired for.

    Written before the job runs: a long run must not leave the slot unclaimed
    and fire a second time on the next poll.
    """
    row = await session.get(JobScheduleRow, job_name)
    if row is None:
        return
    row.last_run_at = fire_at
    await session.commit()


def _to_schedule(row: JobScheduleRow) -> JobSchedule:
    return JobSchedule(
        job_name=row.job_name,
        cron_expr=row.cron_expr,
        timezone=row.timezone,
        enabled=row.enabled,
        last_run_at=row.last_run_at,
    )
