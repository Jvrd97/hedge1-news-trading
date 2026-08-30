# [review:need-review] consilium-runtime-settings
# summary: single-row table holding the consilium seat models and effort levels
# editable from the UI (env values seed it on first read).
from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base

# The table holds exactly one row; the id is pinned so an UPDATE can never
# create a second configuration that nothing reads.
SINGLETON_ID = 1


class ConsiliumSettings(Base):
    """Runtime consilium configuration — one row, edited from the UI.

    Env (`CONSILIUM_*_MODEL`) still supplies the defaults: the row is created
    from them the first time it is read, and overrides them afterwards.
    """

    __tablename__ = "consilium_settings"
    __table_args__ = (
        CheckConstraint(f"id = {SINGLETON_ID}", name="ck_consilium_settings_singleton"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    coordinator_model: Mapped[str] = mapped_column(String(128), nullable=False)
    analyst_model: Mapped[str] = mapped_column(String(128), nullable=False)
    critic_model: Mapped[str] = mapped_column(String(128), nullable=False)
    # NULL effort = leave the flag off and let the CLI pick its own default.
    coordinator_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    analyst_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    critic_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
