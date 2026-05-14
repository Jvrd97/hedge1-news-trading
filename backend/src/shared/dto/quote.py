"""`Quote` — a broker price snapshot, decoupled from any specific broker client.

Produced by `CapitalClient.get_quote()`, consumed by `analysis/` (passed as a
parameter so `analysis/` never imports the broker client — ADR-0003).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

_MID_DIVISOR = Decimal("2")


@dataclass(frozen=True)
class Quote:
    """Current bid/ask for one instrument plus the time it was fetched."""

    bid: Decimal
    ask: Decimal
    fetched_at: datetime

    def mid(self) -> Decimal:
        """Midpoint price — the simple average of bid and ask."""
        return (self.bid + self.ask) / _MID_DIVISOR
