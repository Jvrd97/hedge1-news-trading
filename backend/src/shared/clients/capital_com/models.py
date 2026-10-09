# [review:need-review] security-hardening
# summary: capital_com_epics with a CHECK that keeps leverage within 1..MAX_LEVERAGE.
from typing import Final

from sqlalchemy import Boolean, CheckConstraint, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base

# Leverage multiplies directly into position size. Capital.com's retail cap is
# 20:1 for indices (30:1 only for major FX), so 20 is the ceiling for any epic.
MIN_LEVERAGE: Final[int] = 1
MAX_LEVERAGE: Final[int] = 20
LEVERAGE_CHECK_NAME: Final[str] = "ck_capital_com_epics_leverage_range"


class CapitalComEpic(Base):
    __tablename__ = "capital_com_epics"
    __table_args__ = (
        CheckConstraint(
            f"leverage IS NULL OR (leverage >= {MIN_LEVERAGE} AND leverage <= {MAX_LEVERAGE})",
            name=LEVERAGE_CHECK_NAME,
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    epic: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    tradeable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    keyword: Mapped[str | None] = mapped_column(String, nullable=True)
    leverage: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Broker metadata (`instrumentName` / `instrumentType`), refreshed by the
    # epics loader. Prompts render these so the LLM sees "BTTUSD (BitTorrent,
    # CRYPTOCURRENCIES)" rather than a code it can mistake for Bitcoin.
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    asset_class: Mapped[str | None] = mapped_column(String, nullable=True)
