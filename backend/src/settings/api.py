# [review:need-review] consilium-runtime-settings
# summary: GET/PUT the consilium seat models and effort levels behind
# /api/settings/consilium.
"""FastAPI router for the runtime consilium settings.

GET returns what the next tick will use — the stored row, or the env defaults
when nothing has been saved yet. PUT replaces all three seats at once: a
partial write would leave the panel showing a mix of old and new values.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.settings import repo
from src.settings.defaults import consilium_defaults
from src.settings.repo import EFFORT_LEVELS, ConsiliumConfig, SeatConfig
from src.shared.config import get_settings
from src.shared.db.session import get_session

EffortLevel = Literal["low", "medium", "high", "xhigh", "max"]


class SeatDTO(BaseModel):
    model: str = Field(min_length=1, max_length=128)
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
