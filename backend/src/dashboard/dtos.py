from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from src.analysis.api import LLMCallWithNews, PeriodStats, SignalWithNews
from src.portfolio.schemas import AccountSnapshotDTO


class NewsDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    title: str
    snippet: str
    source: str
    published_at: datetime
    fetched_at: datetime


class SignalDTO(BaseModel):
    """JSON shape for GET /api/signals.

    Absolute price fields are nullable — signals created before migration 0009
    have none. Decimals serialize as strings to avoid float drift.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    news_id: int
    news_title: str
    news_url: str
    asset: str
    direction: str
    confidence: float
    entry_offset_pct: float
    take_profit_pct: float
    stop_loss_pct: float
    entry_price_estimate: Decimal | None
    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    reasoning: str
    clamped: bool
    quote_fetched_at: datetime | None
    processed_at: datetime | None
    created_at: datetime

    @field_serializer("entry_price_estimate", "take_profit_price", "stop_loss_price")
    def _decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_row(cls, row: SignalWithNews) -> SignalDTO:
        return cls(
            id=row.id,
            news_id=row.news_id,
            news_title=row.news_title,
            news_url=row.news_url,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            entry_offset_pct=row.entry_offset_pct,
            take_profit_pct=row.take_profit_pct,
            stop_loss_pct=row.stop_loss_pct,
            entry_price_estimate=row.entry_price_estimate,
            take_profit_price=row.take_profit_price,
            stop_loss_price=row.stop_loss_price,
            reasoning=row.reasoning,
            clamped=row.clamped,
            quote_fetched_at=row.quote_fetched_at,
            processed_at=row.processed_at,
            created_at=row.created_at,
        )


class LLMCallWithNewsDTO(BaseModel):
    """JSON shape for GET /api/llm/calls.

    `raw_response` is the literal model output (Qwen `{relevant, confidence}` or
    the GPT signal JSON); `qwen_confidence` is NULL on GPT rows. Decimals
    serialize as strings to avoid float drift.
    """

    id: int
    news_id: int
    news_title: str
    news_url: str
    model: str
    decision: str
    qwen_confidence: Decimal | None
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: Decimal
    raw_response: dict[str, Any] | None
    created_at: datetime

    @field_serializer("qwen_confidence")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @field_serializer("cost_usd")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)

    @classmethod
    def from_row(cls, row: LLMCallWithNews) -> LLMCallWithNewsDTO:
        return cls(
            id=row.id,
            news_id=row.news_id,
            news_title=row.news_title,
            news_url=row.news_url,
            model=row.model,
            decision=row.decision,
            qwen_confidence=row.qwen_confidence,
            prompt_tokens=row.prompt_tokens,
            completion_tokens=row.completion_tokens,
            cost_usd=row.cost_usd,
            raw_response=row.raw_response,
            created_at=row.created_at,
        )


class PeriodStatsDTO(BaseModel):
    """JSON shape for GET /api/llm/stats — aggregates over a rolling window."""

    total_calls: int
    decision_counts: dict[str, int]
    qwen_confidence_min: float | None
    qwen_confidence_avg: float | None
    qwen_confidence_max: float | None
    borderline_count: int

    @classmethod
    def from_row(cls, stats: PeriodStats) -> PeriodStatsDTO:
        return cls(
            total_calls=stats.total_calls,
            decision_counts=stats.decision_counts,
            qwen_confidence_min=stats.qwen_confidence_min,
            qwen_confidence_avg=stats.qwen_confidence_avg,
            qwen_confidence_max=stats.qwen_confidence_max,
            borderline_count=stats.borderline_count,
        )


class AccountDTO(BaseModel):
    """JSON shape for GET /api/account. Decimals serialize as strings to avoid float drift."""

    account_id: str
    currency: str
    balance: Decimal
    available: Decimal
    profit_loss: Decimal
    equity: Decimal = Field(description="Computed: balance + profit_loss")
    synced_at: datetime

    @field_serializer("balance", "available", "profit_loss", "equity")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)

    @classmethod
    def from_dto(cls, snap: AccountSnapshotDTO) -> AccountDTO:
        return cls(
            account_id=snap.account_id,
            currency=snap.currency,
            balance=snap.balance,
            available=snap.available,
            profit_loss=snap.profit_loss,
            equity=snap.equity,
            synced_at=snap.synced_at,
        )
