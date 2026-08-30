# [review:need-review] run11-09-filter-impact-score
# summary: analysis models; llm_calls gained the filter impact score column
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base
from src.shared.db.numeric import PRICE_NUMERIC


class LLMCall(Base):
    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    news_id: Mapped[int] = mapped_column(Integer, ForeignKey("news.id"), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    decision: Mapped[str] = mapped_column(String(50), nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(10, 6), nullable=False, default=Decimal("0")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Stamped from the orchestrator tick so runs-detail aggregations can
    # join llm_calls to orchestrator_runs. NULL on legacy rows written
    # before migration c0d1e2f3a4b5.
    run_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("orchestrator_runs.id"), nullable=True
    )
    qwen_confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    # Filter-stage price-impact score, 0.0-1.0 (run11-09). What the relevance
    # gate compares against; `qwen_confidence` is kept as telemetry. NULL on
    # non-filter calls and on rows written before migration a4b5c6d7e8f9.
    impact: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    raw_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Verbatim system + user messages array (`[{role, content}, ...]`) that
    # produced this call. NULL on legacy rows written before
    # f9a0b1c2d3e4 — the UI surfaces those as "prompt not recorded".
    prompt_text: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    # Set when this call was emitted as part of a consilium turn-loop —
    # links one LLM exchange to the AssetSynthesis it contributed to.
    synthesis_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("asset_synthesis.id"), nullable=True
    )


class Signal(Base):
    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    news_id: Mapped[int] = mapped_column(Integer, ForeignKey("news.id"), nullable=False)
    asset: Mapped[str] = mapped_column(String(50), nullable=False)
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    entry_offset_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    take_profit_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    stop_loss_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    # Absolute prices the LLM emits from the quote in its prompt (ADR-0023).
    # Nullable: signals created before migration 0009 have none.
    take_profit_price: Mapped[Decimal | None] = mapped_column(PRICE_NUMERIC, nullable=True)
    stop_loss_price: Mapped[Decimal | None] = mapped_column(PRICE_NUMERIC, nullable=True)
    entry_price_estimate: Mapped[Decimal | None] = mapped_column(
        PRICE_NUMERIC, nullable=True
    )
    quote_fetched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    clamped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Set by Phase 3 once risk/execution has consumed this signal.
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AssetSynthesis(Base):
    """Stage-2 synthesizer verdict for one (tick, asset).

    Written once per asset per tick (UNIQUE(tick_id, asset)). `signal_id` links
    the `signals` row the synthesizer produced when `direction` is BUY/SELL;
    on NONE the FK is NULL and no signal is written.
    """

    __tablename__ = "asset_synthesis"
    __table_args__ = (
        UniqueConstraint("tick_id", "asset", name="uq_asset_synthesis_tick_asset"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tick_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orchestrator_runs.id"), nullable=False
    )
    asset: Mapped[str] = mapped_column(String(32), nullable=False)
    signal_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("signals.id"), nullable=True
    )
    direction: Mapped[str | None] = mapped_column(String(8), nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prompt_text: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    # Consilium scaffold (consilium-02): true when the verdict came from a
    # degraded multi-agent loop (e.g. single-agent fallback).
    degraded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    degraded_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ConsiliumTurn(Base):
    """One LLM exchange inside a consilium turn-loop.

    Each turn is also recorded in `llm_calls` with `synthesis_id` set to the
    same `AssetSynthesis.id`; the two rows are written in the same transaction
    so a failed turn never leaves a half-written telemetry trail.
    """

    __tablename__ = "consilium_turns"
    __table_args__ = (
        UniqueConstraint(
            "synthesis_id", "turn_idx", name="uq_consilium_turns_synthesis_turn"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    synthesis_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("asset_synthesis.id"), nullable=False
    )
    turn_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    agent: Mapped[str] = mapped_column(String(32), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    raw_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ConsiliumVerdict(Base):
    """One agent's final verdict for a consilium synthesis.

    PRIMARY KEY (synthesis_id, agent) so a single agent cannot vote twice for
    the same synthesis. `has_veto` lets a future aggregation rule (slice 04)
    short-circuit on a single negative voice without changing this schema.
    """

    __tablename__ = "consilium_verdicts"

    synthesis_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("asset_synthesis.id"), primary_key=True
    )
    agent: Mapped[str] = mapped_column(String(32), primary_key=True)
    direction: Mapped[str | None] = mapped_column(String(8), nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_veto: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class NewsClassification(Base):
    """Stage-1 classifier verdict for one news item.

    One row per news (UNIQUE on news_id). `asset` is NULL when the classifier
    decided no tradeable asset is meaningfully affected — `direction` and
    `confidence` are NULL in that case too.
    """

    __tablename__ = "news_classifications"
    __table_args__ = (
        UniqueConstraint("news_id", name="uq_news_classifications_news_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    news_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("news.id"), nullable=False
    )
    asset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    direction: Mapped[str | None] = mapped_column(String(8), nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prompt_text: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
