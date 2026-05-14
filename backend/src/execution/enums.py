"""StrEnums for the execution module — asset universe, trade FSM states, events.

`Direction` is a local copy (issue 4c allows re-import or local). Keeping it local
means `execution/` does not import `analysis/` internals; the string values match
`analysis.Direction` so DB rows are interchangeable.
"""

from __future__ import annotations

from enum import StrEnum


class AssetCode(StrEnum):
    """The v1 asset universe. Only SPY is mapped to a Capital.com epic in slice #1."""

    SPY = "SPY"
    QQQ = "QQQ"
    IWM = "IWM"
    DIA = "DIA"
    GLD = "GLD"
    TLT = "TLT"


class Direction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    NONE = "NONE"


class TradeStatus(StrEnum):
    """FSM states for a `trades` row. PENDING/SENT are non-terminal."""

    PENDING = "PENDING"
    SENT = "SENT"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"


class TradeEvent(StrEnum):
    """Events that drive the trade FSM. See `executor.fsm_next`."""

    ORDER_SENT = "order_sent"  # broker accepted the POST /positions, gave a dealReference
    CONFIRMED = "confirmed"  # GET /confirms returned ACCEPTED
    REJECTED = "rejected"  # broker rejected the order (4xx or confirms REJECTED)
    ABANDONED = "abandoned"  # transport failure or defensive recovery of a stuck PENDING
