"""FastAPI router for the Capital.com epics admin UI.

Read-only listing plus a single mutation: flip the `tradeable` flag for one
epic. Population of the table is handled offline by the `epics` loader script
(`python -m src.shared.clients.capital_com.epics`); this router never reaches
out to Capital.com itself.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.clients.capital_com import repo
from src.shared.clients.capital_com.epics import refresh_all_epics
from src.shared.clients.capital_com.errors import CapitalTransportError
from src.shared.db.session import get_session


class EpicDTO(BaseModel):
    epic: str
    tradeable: bool

    @classmethod
    def from_row(cls, row: object) -> EpicDTO:
        # `row` is a CapitalComEpic ORM instance; kept loosely typed to avoid
        # leaking the model into the API layer's public signature.
        return cls(epic=row.epic, tradeable=row.tradeable)  # type: ignore[attr-defined]


class EpicPatch(BaseModel):
    tradeable: bool


class RefreshResult(BaseModel):
    fetched: int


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
    """Toggle `tradeable` for one epic. 404 if the epic is not in the table."""
    try:
        await repo.set_epic_tradeable(session, epic, body.tradeable)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    row = await repo.get_epic_by_name(session, epic)
    if row is None:  # defensive: row vanished between write and read
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Epic '{epic}' not found",
        )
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


__all__ = ["EpicDTO", "EpicPatch", "RefreshResult", "router"]
