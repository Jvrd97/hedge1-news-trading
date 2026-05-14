"""Public DTOs and exceptions for the portfolio module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


class NoSnapshotError(Exception):
    """Raised when `snapshot_account()` is called but no snapshot has been persisted yet."""


@dataclass(frozen=True)
class AccountSnapshotDTO:
    account_id: str
    currency: str
    balance: Decimal
    available: Decimal
    profit_loss: Decimal
    synced_at: datetime

    @property
    def equity(self) -> Decimal:
        return self.balance + self.profit_loss
