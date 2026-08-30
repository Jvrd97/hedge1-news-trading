# [review:need-review] run11-03-price-precision
# summary: OHLC candle model; OHLCV columns widened to Numeric(28,12).
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base
from src.shared.db.numeric import PRICE_NUMERIC


class Price(Base):
    """One OHLC candle for one instrument at one resolution. Mid prices;
    `UNIQUE(epic, ts, resolution)` makes the backfill idempotent across
    resolutions (ADR-0011)."""

    __tablename__ = "prices"
    __table_args__ = (
        UniqueConstraint("epic", "ts", "resolution", name="uq_prices_epic_ts_resolution"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    epic: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolution: Mapped[str] = mapped_column(String(8), nullable=False)
    open: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    high: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    low: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    close: Mapped[Decimal] = mapped_column(PRICE_NUMERIC, nullable=False)
    volume: Mapped[Decimal | None] = mapped_column(PRICE_NUMERIC, nullable=True)
