# [review:need-review] run11-03-price-precision
# summary: execution models; intent/trade price columns widened to Numeric(28,12).
"""SQLAlchemy models for the execution module — `trade_intents` and `trades`.

Idempotency is structural (ADR-0012 refined): `trade_intents.signal_id` is UNIQUE
(one intent per signal), `trades.intent_id` is UNIQUE (one trade per intent), and
a partial UNIQUE index `trades_active_per_asset` allows at most one non-terminal
trade per asset. There is intentionally no `client_request_id` column — Capital.com
has no native idempotency key.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base
from src.shared.db.numeric import PRICE_NUMERIC


class TradeIntent(Base):
    """A risk-approved order, sized and validated, awaiting execution."""

    __tablename__ = "trade_intents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    signal_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("signals.id"), nullable=False, unique=True
    )
    asset: Mapped[str] = mapped_column(String(50), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    size: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    take_profit_price: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    stop_loss_price: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    entry_price_estimate: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class Trade(Base):
    """One execution attempt against the broker. `status` is the FSM state."""

    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    intent_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("trade_intents.id"), nullable=False, unique=True
    )
    asset: Mapped[str] = mapped_column(String(50), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    size: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    entry_price_estimate: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    take_profit_price: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    stop_loss_price: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    broker_deal_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # closed_at / closed_price stay NULL in slice #1 — populated by the slice #2
    # WebSocket close-event listener.
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    closed_price: Mapped[Decimal | None] = mapped_column(PRICE_NUMERIC, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
