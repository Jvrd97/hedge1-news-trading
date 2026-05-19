"""Public frozen-dataclass DTOs for the execution module (ADR-0003).

`TradeIntentDTO` is produced by `risk` (via `execution.api.create_trade_intent`)
and consumed by `ExecutionService.execute`. `TradeDTO` is the result of an
execution attempt, also read by `dashboard` for `GET /api/trades`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from src.execution.enums import TradeStatus


@dataclass(frozen=True)
class TradeIntentDTO:
    """A persisted, risk-approved order awaiting execution."""

    id: int
    signal_id: int
    asset: str
    direction: str
    size: Decimal
    take_profit_price: Decimal
    stop_loss_price: Decimal
    entry_price_estimate: Decimal
    created_at: datetime


@dataclass(frozen=True)
class TradeDTO:
    """One execution attempt and its FSM state."""

    id: int
    intent_id: int
    asset: str
    direction: str
    size: Decimal
    entry_price_estimate: Decimal
    take_profit_price: Decimal
    stop_loss_price: Decimal
    status: TradeStatus
    broker_deal_reference: str | None
    broker_order_id: str | None
    failure_reason: str | None
    closed_at: datetime | None
    closed_price: Decimal | None
    created_at: datetime


@dataclass(frozen=True)
class TradeMarkerDTO:
    """One executed trade reduced to the fields the chart overlay needs.

    `signal_id` is the originating `signals.id` (joined via `trade_intents`).
    `entry_price` reuses `trades.entry_price_estimate` for the tracer-bullet
    slice — slippage handling against the actual fill price is a later slice.
    """

    trade_id: int
    intent_id: int
    signal_id: int
    asset: str
    direction: str
    entry_ts: datetime
    entry_price: Decimal
    exit_ts: datetime | None
    exit_price: Decimal | None
