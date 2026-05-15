from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import BigInteger, Date, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base


class Price(Base):
    """One daily OHLC candle for one instrument. Mid prices; `UNIQUE(epic, ts)`
    makes the backfill idempotent (ADR-0011)."""

    __tablename__ = "prices"
    __table_args__ = (UniqueConstraint("epic", "ts", name="uq_prices_epic_ts"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    epic: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    ts: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    volume: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
