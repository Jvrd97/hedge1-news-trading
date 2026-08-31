# [review:need-review] selfreview-05
# summary: GET/PUT the consilium seats, the report narrator model and the job
# schedules behind /api/settings.
"""FastAPI router for the runtime settings the UI edits.

GET returns what the next run will use — the stored row, or the env defaults
when nothing has been saved yet. PUT replaces all three consilium seats at
once: a partial write would leave the panel showing a mix of old and new
values. The report narrator is its own resource, changed for its own reasons.
Schedules are addressed one job at a time, since they are independent of each
other.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.scheduler.schedules import InvalidScheduleError, JobSchedule, next_run_at
from src.settings import repo
from src.settings.defaults import consilium_defaults, report_defaults
from src.settings.models import (
    CRON_EXPR_MAX_LENGTH,
    MODEL_NAME_MAX_LENGTH,
    TIMEZONE_MAX_LENGTH,
)
from src.settings.repo import EFFORT_LEVELS, ConsiliumConfig, ReportConfig, SeatConfig
from src.shared.config import get_settings
from src.shared.db.session import get_session

EffortLevel = Literal["low", "medium", "high", "xhigh", "max"]


class SeatDTO(BaseModel):
    model: str = Field(min_length=1, max_length=MODEL_NAME_MAX_LENGTH)
    # None = omit --effort and let the CLI apply its own default.
    effort: EffortLevel | None = None


class ConsiliumSettingsDTO(BaseModel):
    coordinator: SeatDTO
    analyst: SeatDTO
    critic: SeatDTO

    @classmethod
    def from_config(cls, config: ConsiliumConfig) -> ConsiliumSettingsDTO:
        return cls(
            coordinator=SeatDTO(
                model=config.coordinator.model, effort=_effort(config.coordinator.effort)
            ),
            analyst=SeatDTO(model=config.analyst.model, effort=_effort(config.analyst.effort)),
            critic=SeatDTO(model=config.critic.model, effort=_effort(config.critic.effort)),
        )

    def to_config(self) -> ConsiliumConfig:
        return ConsiliumConfig(
            coordinator=SeatConfig(self.coordinator.model, self.coordinator.effort),
            analyst=SeatConfig(self.analyst.model, self.analyst.effort),
            critic=SeatConfig(self.critic.model, self.critic.effort),
        )


def _effort(value: str | None) -> EffortLevel | None:
    """Narrow a stored string to the DTO's literal, dropping anything stale.

    A row written before a level was renamed must not break the whole GET.
    """
    return value if value in EFFORT_LEVELS else None  # type: ignore[return-value]


router = APIRouter(tags=["settings"], prefix="/settings")


@router.get("/consilium", response_model=ConsiliumSettingsDTO)
async def read_consilium_settings(
    session: AsyncSession = Depends(get_session),
) -> ConsiliumSettingsDTO:
    """Configuration the next tick will run with."""
    config = await repo.load(session, defaults=consilium_defaults(get_settings()))
    return ConsiliumSettingsDTO.from_config(config)


@router.put("/consilium", response_model=ConsiliumSettingsDTO)
async def write_consilium_settings(
    payload: ConsiliumSettingsDTO,
    session: AsyncSession = Depends(get_session),
) -> ConsiliumSettingsDTO:
    """Replace all three seats; takes effect from the next tick."""
    try:
        stored = await repo.save(session, payload.to_config())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ConsiliumSettingsDTO.from_config(stored)


class ReportSettingsDTO(BaseModel):
    """Which model writes the narrative over a report's metrics."""

    narrator_model: str = Field(min_length=1, max_length=MODEL_NAME_MAX_LENGTH)

    @classmethod
    def from_config(cls, config: ReportConfig) -> ReportSettingsDTO:
        return cls(narrator_model=config.narrator_model)

    def to_config(self) -> ReportConfig:
        return ReportConfig(narrator_model=self.narrator_model)


@router.get("/reports", response_model=ReportSettingsDTO)
async def read_report_settings(
    session: AsyncSession = Depends(get_session),
) -> ReportSettingsDTO:
    """Model the next report's narrative will be written by."""
    config = await repo.load_report(session, defaults=report_defaults(get_settings()))
    return ReportSettingsDTO.from_config(config)


@router.put("/reports", response_model=ReportSettingsDTO)
async def write_report_settings(
    payload: ReportSettingsDTO,
    session: AsyncSession = Depends(get_session),
) -> ReportSettingsDTO:
    """Replace the narrator model; takes effect from the next report."""
    try:
        stored = await repo.save_report(session, payload.to_config())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ReportSettingsDTO.from_config(stored)


class ScheduleDTO(BaseModel):
    """One job schedule as the settings panel sees it.

    `next_run_at` is derived, never stored: it is the answer the operator is
    actually after when editing a cron expression, and it is `None` for a
    disabled job or for a row too corrupt to read.
    """

    job_name: str
    cron_expr: str
    timezone: str
    enabled: bool
    last_run_at: datetime | None
    next_run_at: datetime | None

    @classmethod
    def from_schedule(cls, schedule: JobSchedule, now: datetime) -> ScheduleDTO:
        return cls(
            job_name=schedule.job_name,
            cron_expr=schedule.cron_expr,
            timezone=schedule.timezone,
            enabled=schedule.enabled,
            last_run_at=schedule.last_run_at,
            next_run_at=_next_run_or_none(schedule, now),
        )


class ScheduleUpdateDTO(BaseModel):
    """The three fields an operator may change. The job name is the URL."""

    cron_expr: str = Field(min_length=1, max_length=CRON_EXPR_MAX_LENGTH)
    timezone: str = Field(min_length=1, max_length=TIMEZONE_MAX_LENGTH)
    enabled: bool


def _next_run_or_none(schedule: JobSchedule, now: datetime) -> datetime | None:
    """Next firing, or `None` if this row cannot produce one.

    A row written through this API always validates; one edited straight in
    SQL might not, and a single bad row must not blank the whole panel.
    """
    try:
        return next_run_at(schedule, now)
    except InvalidScheduleError:
        return None


@router.get("/schedules", response_model=list[ScheduleDTO])
async def read_schedules(
    session: AsyncSession = Depends(get_session),
) -> list[ScheduleDTO]:
    """Every job schedule, with the moment each one fires next."""
    now = datetime.now(UTC)
    return [ScheduleDTO.from_schedule(s, now) for s in await repo.list_schedules(session)]


@router.put("/schedules/{job_name}", response_model=ScheduleDTO)
async def write_schedule(
    job_name: str,
    payload: ScheduleUpdateDTO,
    session: AsyncSession = Depends(get_session),
) -> ScheduleDTO:
    """Rewrite one schedule; the scheduler picks it up without a restart."""
    try:
        updated = await repo.update_schedule(
            session,
            job_name,
            cron_expr=payload.cron_expr,
            timezone=payload.timezone,
            enabled=payload.enabled,
        )
    except InvalidScheduleError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job: {job_name!r}"
        )
    return ScheduleDTO.from_schedule(updated, datetime.now(UTC))
