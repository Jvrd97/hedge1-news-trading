"""PortfolioServiceImpl — read latest snapshot, sync money-only state from broker.

Per ADR-0011: each `sync_from_broker()` is one INSERT in one transaction.
Per ADR-0020: this module is money-only — no positions, no trades.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from src.portfolio import repo
from src.portfolio.models import AccountSnapshot
from src.portfolio.schemas import AccountSnapshotDTO, NoSnapshotError

if TYPE_CHECKING:
    from src.shared.clients.capital_com import CapitalClient

logger = logging.getLogger(__name__)


def snapshot_to_dto(row: AccountSnapshot) -> AccountSnapshotDTO:
    return AccountSnapshotDTO(
        account_id=row.account_id,
        currency=row.currency,
        balance=row.balance,
        available=row.available,
        profit_loss=row.profit_loss,
        synced_at=row.synced_at,
    )


class PortfolioServiceImpl:
    def __init__(
        self,
        *,
        session: AsyncSession,
        capital_client: CapitalClient,
    ) -> None:
        self._session = session
        self._capital = capital_client

    async def snapshot_account(self) -> AccountSnapshotDTO:
        """Return the latest persisted snapshot. Raises NoSnapshotError if empty."""
        row = await repo.latest_snapshot(self._session)
        if row is None:
            raise NoSnapshotError("No account snapshot persisted yet.")
        return snapshot_to_dto(row)

    async def sync_from_broker(self) -> AccountSnapshotDTO:
        """Pull /accounts from Capital.com, INSERT one snapshot row, return DTO."""
        account = await self._capital.get_account()
        row = await repo.insert_snapshot(
            self._session,
            account_id=account.account_id,
            currency=account.currency,
            balance=account.balance,
            available=account.available,
            profit_loss=account.profit_loss,
        )
        await self._session.commit()
        # After commit, the row is refreshed; identity stays valid.
        await self._session.refresh(row)
        logger.info(
            "account_snapshot_synced account_id=%s balance=%s available=%s pnl=%s",
            row.account_id,
            row.balance,
            row.available,
            row.profit_loss,
        )
        return snapshot_to_dto(row)
