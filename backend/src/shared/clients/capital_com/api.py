# [review:need-review] security-hardening
# summary: epics admin router; PATCH bounds leverage to MIN_LEVERAGE..MAX_LEVERAGE
"""FastAPI router for the Capital.com epics admin UI.

Read-only listing plus mutations: flip `tradeable`, edit news-search `keyword`,
and request an LLM-suggested keyword string for one epic. Population of the
table is handled offline by the `epics` loader script
(`python -m src.shared.clients.capital_com.epics`); this router never reaches
out to Capital.com itself.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import suggest_keywords_for_epic
from src.shared.clients.capital_com import repo
from src.shared.clients.capital_com.epics import refresh_all_epics
from src.shared.clients.capital_com.errors import CapitalTransportError
from src.shared.clients.capital_com.models import MAX_LEVERAGE, MIN_LEVERAGE
from src.shared.db.session import get_session


class EpicDTO(BaseModel):
    epic: str
    tradeable: bool
    keyword: str | None = None
    leverage: int | None = None
    # Broker metadata, filled by the epics loader. Null until the first
    # refresh after the name columns landed.
    name: str | None = None
    asset_class: str | None = None

    @classmethod
    def from_row(cls, row: object) -> EpicDTO:
        return cls(
            epic=row.epic,  # type: ignore[attr-defined]
            tradeable=row.tradeable,  # type: ignore[attr-defined]
            keyword=row.keyword,  # type: ignore[attr-defined]
            leverage=row.leverage,  # type: ignore[attr-defined]
            name=row.name,  # type: ignore[attr-defined]
            asset_class=row.asset_class,  # type: ignore[attr-defined]
        )


class EpicPatch(BaseModel):
    tradeable: bool | None = None
    keyword: str | None = None
    # Multiplies straight into position size, so it is bounded here and by a
    # CHECK constraint on the column.
    leverage: int | None = Field(default=None, ge=MIN_LEVERAGE, le=MAX_LEVERAGE)


class RefreshResult(BaseModel):
    fetched: int


class KeywordSuggestion(BaseModel):
    keyword: str


router = APIRouter(tags=["epics"], prefix="/epics")


@router.get("", response_model=list[EpicDTO])
async def list_epics(session: AsyncSession = Depends(get_session)) -> list[EpicDTO]:
    """Every row in `capital_com_epics`, ordered by epic for stable UI."""
    rows = await repo.get_all_epics(session)
    rows = sorted(rows, key=lambda r: r.epic)
    return [EpicDTO.from_row(r) for r in rows]


@router.patch("/{epic}", response_model=EpicDTO)
async def update_epic(
    epic: str,
    body: EpicPatch,
    session: AsyncSession = Depends(get_session),
) -> EpicDTO:
    """Update `tradeable`, `keyword`, and/or `leverage` for one epic. 404 if not found."""
    if body.tradeable is None and body.keyword is None and body.leverage is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one of `tradeable`, `keyword`, or `leverage` must be provided",
        )
    try:
        row = await repo.update_epic(
            session,
            epic,
            tradeable=body.tradeable,
            keyword=body.keyword,
            leverage=body.leverage,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return EpicDTO.from_row(row)


@router.post("/refresh", response_model=RefreshResult)
async def refresh_epics() -> RefreshResult:
    """Walk Capital.com marketnavigation and upsert new epics into the table.
    Idempotent — `tradeable` flags on existing rows are preserved. Blocks the
    request for ~10-30s while the walk runs; clients should show a spinner.
    """
    try:
        count = await refresh_all_epics()
    except CapitalTransportError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Capital.com refused: {exc}",
        ) from exc
    return RefreshResult(fetched=count)


@router.post("/{epic}/suggest-keywords", response_model=KeywordSuggestion)
async def suggest_keywords(epic: str) -> KeywordSuggestion:
    """Ask the LLM for a Currents-API-friendly keyword string for one epic.

    Does not persist — the UI shows the result, the user edits if they want,
    then PATCHes the epic to save. Routes through `analysis/` per ADR-0013.
    """
    try:
        keyword = await suggest_keywords_for_epic(epic)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM call failed: {exc}",
        ) from exc
    return KeywordSuggestion(keyword=keyword)


__all__ = [
    "EpicDTO",
    "EpicPatch",
    "KeywordSuggestion",
    "RefreshResult",
    "router",
]
