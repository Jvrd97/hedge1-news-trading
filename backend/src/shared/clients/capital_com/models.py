# [review:need-review] run11-01-epic-instrument-names
# summary: capital_com_epics gains name/asset_class columns
from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base


class CapitalComEpic(Base):
    __tablename__ = "capital_com_epics"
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
