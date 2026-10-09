# [review:need-review] news-themes
# summary: adds NewsTheme — a sector/macro theme with its own Currents queries
# and the basket of epics it moves.
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base


class News(Base):
    __tablename__ = "news"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # SHA-256 of title|published|url — deduplication key for Currents API ingestion.
    uuid_from_elements: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    url_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    snippet: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    full_text: Mapped[str] = mapped_column(Text, nullable=True)



BLOCK_SCRAPER_THRESHOLD = 3


class URLWhitelistEntry(Base):
    __tablename__ = "url_whitelist"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    url_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    block_score: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    # True when block_score exceeds threshold — computed by Postgres, never written by app.
    block_scraper: Mapped[bool] = mapped_column(
        Computed(f"block_score > {BLOCK_SCRAPER_THRESHOLD}", persisted=True),
        nullable=False,
    )


THEME_NAME_MAX_LENGTH = 128
THEME_DIRECTION_MAX_LENGTH = 4


class NewsTheme(Base):
    """A sector or macro shock the news fetch searches for on its own.

    `search_terms` is a comma-separated list of Currents queries (one request
    per term, like `capital_com_epics.keyword`). `epics` is the basket the
    theme moves; it is intersected with the tradeable set at runtime, so a code
    the broker does not list is simply ignored. `direction_hint` is the
    typical effect on the basket (`BUY`/`SELL`) or NULL when it depends on the
    story.
    """

    __tablename__ = "news_themes"
    __table_args__ = (
        UniqueConstraint("name", name="uq_news_themes_name"),
        CheckConstraint(
            "direction_hint IS NULL OR direction_hint IN ('BUY', 'SELL')",
            name="ck_news_themes_direction_hint",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(THEME_NAME_MAX_LENGTH), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    search_terms: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    epics: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, server_default="{}"
    )
    direction_hint: Mapped[str | None] = mapped_column(
        String(THEME_DIRECTION_MAX_LENGTH), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
