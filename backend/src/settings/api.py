# [review:need-review] apikeys-01
# summary: added the credentials resource — masks out, values in, one verify
# call per provider, the three of them behind require_auth_enabled.
"""FastAPI router for the runtime settings the UI edits.

GET returns what the next run will use — the stored row, or the env defaults
when nothing has been saved yet. PUT replaces all three consilium seats at
once: a partial write would leave the panel showing a mix of old and new
values. The report narrator is its own resource, changed for its own reasons.
Schedules are addressed one job at a time, since they are independent of each
other.

The credentials resource is the exception to "GET returns what the next run
will use": it returns a *mask* of that value. No route in this file, and no
route anywhere, puts a full credential in a response body — which is also why
all three credential routes carry `require_auth_enabled` (ADR-0030). The gate
can be switched off, and a deployment with it off must not offer a form that
writes broker credentials for a live trading account.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.scheduler.schedules import InvalidScheduleError, JobSchedule, next_run_at
from src.settings import credentials, repo
from src.settings.credentials import (
    CredentialName,
    CredentialStatus,
    get_resolved_settings,
)
from src.settings.defaults import consilium_defaults, report_defaults, risk_defaults
from src.settings.models import (
    CRON_EXPR_MAX_LENGTH,
    MODEL_NAME_MAX_LENGTH,
    TIMEZONE_MAX_LENGTH,
)
from src.settings.repo import (
    EFFORT_LEVELS,
    MAX_POSITION_PCT,
    ConsiliumConfig,
    ReportConfig,
    RiskConfig,
    SeatConfig,
)
from src.settings.verification import VerificationResult, verify
from src.shared.auth import require_auth_enabled
from src.shared.config import Settings, get_settings
from src.shared.crypto import (
    DecryptionError,
    MasterKeyInvalidError,
    MasterKeyMissingError,
)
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
    optimist: SeatDTO

    @classmethod
    def from_config(cls, config: ConsiliumConfig) -> ConsiliumSettingsDTO:
        return cls(
            coordinator=SeatDTO(
                model=config.coordinator.model, effort=_effort(config.coordinator.effort)
            ),
            analyst=SeatDTO(model=config.analyst.model, effort=_effort(config.analyst.effort)),
            critic=SeatDTO(model=config.critic.model, effort=_effort(config.critic.effort)),
            optimist=SeatDTO(
                model=config.optimist.model, effort=_effort(config.optimist.effort)
            ),
        )

    def to_config(self) -> ConsiliumConfig:
        return ConsiliumConfig(
            coordinator=SeatConfig(self.coordinator.model, self.coordinator.effort),
            analyst=SeatConfig(self.analyst.model, self.analyst.effort),
            critic=SeatConfig(self.critic.model, self.critic.effort),
            optimist=SeatConfig(self.optimist.model, self.optimist.effort),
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
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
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
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return ReportSettingsDTO.from_config(stored)


class RiskSettingsDTO(BaseModel):
    """Per-trade share of equity as a fraction: 0.02 is 2%."""

    position_pct: Decimal = Field(gt=0, le=MAX_POSITION_PCT, decimal_places=4)

    @classmethod
    def from_config(cls, config: RiskConfig) -> RiskSettingsDTO:
        return cls(position_pct=config.position_pct)

    def to_config(self) -> RiskConfig:
        return RiskConfig(position_pct=self.position_pct)


@router.get("/risk", response_model=RiskSettingsDTO)
async def read_risk_settings(
    session: AsyncSession = Depends(get_session),
) -> RiskSettingsDTO:
    """Share of equity the next trade is sized from."""
    config = await repo.load_risk(session, defaults=risk_defaults(get_settings()))
    return RiskSettingsDTO.from_config(config)


@router.put("/risk", response_model=RiskSettingsDTO)
async def write_risk_settings(
    payload: RiskSettingsDTO,
    session: AsyncSession = Depends(get_session),
) -> RiskSettingsDTO:
    """Replace the share; takes effect from the next tick's sizing."""
    try:
        stored = await repo.save_risk(session, payload.to_config())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return RiskSettingsDTO.from_config(stored)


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
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown job: {job_name!r}"
        )
    return ScheduleDTO.from_schedule(updated, datetime.now(UTC))


# ── credentials ─────────────────────────────────────────────────────────────
#
# Every route below carries `require_auth_enabled` on top of the app-level gate
# (ADR-0030). The gate is allowed to be off — tailnet-only deployments and
# `make dev` run that way — but a form that writes the credentials of a live
# broker account is not something to serve to an unauthenticated caller.

# The three failures that mean "the encryption key is wrong or absent". They
# are configuration, not a bad request, so they answer 503 with the actionable
# message the crypto module writes. None of those messages contains a value.
_MASTER_KEY_FAILURES = (MasterKeyMissingError, MasterKeyInvalidError, DecryptionError)


class CredentialDTO(BaseModel):
    """One credential as the operator is allowed to see it.

    `mask` is a tail, never a value; `source` says which of the two homes the
    resolved value came from, so "I saved it and nothing changed" is a
    question the panel can answer on its own.
    """

    name: CredentialName
    is_set: bool
    mask: str
    source: Literal["database", "env", "unset"]

    @classmethod
    def from_status(cls, status_: CredentialStatus) -> CredentialDTO:
        return cls(
            name=status_.name,
            is_set=status_.is_set,
            mask=status_.mask,
            source=status_.source.value,
        )


class CredentialsDTO(BaseModel):
    """The whole credentials panel."""

    master_key_configured: bool
    credentials: list[CredentialDTO]


class CredentialsWriteDTO(BaseModel):
    """What the form posts.

    `values` carries only the fields the operator retyped — a blank one is
    ignored rather than treated as an erasure, because the form submits all
    five every time and the broker pair must survive an unrelated edit.
    `clear` is the explicit erasure, a separate control in the UI.
    """

    values: dict[CredentialName, str] = Field(default_factory=dict)
    clear: list[CredentialName] = Field(default_factory=list)


class VerificationDTO(BaseModel):
    """The answer to "does this key work?" — a verdict and a fixed phrase."""

    name: CredentialName
    verdict: Literal["valid", "invalid", "unknown"]
    detail: str

    @classmethod
    def from_result(cls, result: VerificationResult) -> VerificationDTO:
        return cls(
            name=result.name,
            verdict=result.verdict.value,
            detail=result.detail,
        )


async def _credentials_view(session: AsyncSession, settings: Settings) -> CredentialsDTO:
    statuses = await credentials.statuses(session, settings=settings)
    return CredentialsDTO(
        master_key_configured=credentials.master_key_configured(settings),
        credentials=[CredentialDTO.from_status(s) for s in statuses],
    )


@router.get(
    "/credentials",
    response_model=CredentialsDTO,
    dependencies=[Depends(require_auth_enabled)],
)
async def read_credentials(
    session: AsyncSession = Depends(get_session),
) -> CredentialsDTO:
    """Masks and provenance for all five credentials. No values, ever."""
    try:
        return await _credentials_view(session, get_settings())
    except _MASTER_KEY_FAILURES as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc


@router.put(
    "/credentials",
    response_model=CredentialsDTO,
    dependencies=[Depends(require_auth_enabled)],
)
async def write_credentials(
    payload: CredentialsWriteDTO,
    session: AsyncSession = Depends(get_session),
) -> CredentialsDTO:
    """Store what was retyped, erase what was explicitly cleared.

    Answers with the same view GET returns, so the panel refreshes its masks
    from the write instead of guessing what it just saved.
    """
    settings = get_settings()
    try:
        await credentials.store(
            session, settings=settings, values=payload.values, clear=payload.clear
        )
        return await _credentials_view(session, settings)
    except _MASTER_KEY_FAILURES as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post(
    "/credentials/{name}/verify",
    response_model=VerificationDTO,
    dependencies=[Depends(require_auth_enabled)],
)
async def verify_credential(
    name: CredentialName,
    settings: Settings = Depends(get_resolved_settings),
) -> VerificationDTO:
    """Ask the provider whether it accepts the value this deployment resolves to.

    The credential travels to the provider and nowhere else: the response
    carries a verdict and a phrase from a fixed vocabulary, never a value and
    never an upstream error body.
    """
    try:
        return VerificationDTO.from_result(await verify(name, settings))
    except _MASTER_KEY_FAILURES as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
