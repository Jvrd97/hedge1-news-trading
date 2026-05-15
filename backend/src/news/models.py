from __future__ import annotations

from datetime import datetime

from sqlalchemy import Computed, DateTime, String, Text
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
