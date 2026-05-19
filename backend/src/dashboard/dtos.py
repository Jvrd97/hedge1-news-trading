from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from src.analysis.api import LLMCallWithNews, PeriodStats, SignalWithNews
from src.execution.api import TradeDTO as TradeRecord
from src.portfolio.schemas import AccountSnapshotDTO


class NewsDTO(BaseModel):
    """One news row enriched for the News tab.

    `full_text` is the scraped article body — may be `None` when the scraper
    couldn't reach the source (paywall, redirect, blocked domain). `processed`
    is True when at least one LLM call references this news_id, i.e. the
    pipeline has already evaluated it.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    url: str
    title: str
    snippet: str
    source: str
    published_at: datetime
    fetched_at: datetime
    full_text: str | None = None
    processed: bool = False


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
    run_id: int | None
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
            run_id=row.run_id,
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


class TradeDTO(BaseModel):
    """JSON shape for GET /api/trades. Decimals serialize as strings to avoid float drift."""

    id: int
    intent_id: int
    asset: str
    direction: str
    size: Decimal
    entry_price_estimate: Decimal
    take_profit_price: Decimal
    stop_loss_price: Decimal
    status: str
    broker_deal_reference: str | None
    broker_order_id: str | None
    failure_reason: str | None
    closed_at: datetime | None
    closed_price: Decimal | None
    created_at: datetime

    @field_serializer(
        "size",
        "entry_price_estimate",
        "take_profit_price",
        "stop_loss_price",
    )
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)

    @field_serializer("closed_price")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_record(cls, row: TradeRecord) -> TradeDTO:
        return cls(
            id=row.id,
            intent_id=row.intent_id,
            asset=row.asset,
            direction=row.direction,
            size=row.size,
            entry_price_estimate=row.entry_price_estimate,
            take_profit_price=row.take_profit_price,
            stop_loss_price=row.stop_loss_price,
            status=row.status.value,
            broker_deal_reference=row.broker_deal_reference,
            broker_order_id=row.broker_order_id,
            failure_reason=row.failure_reason,
            closed_at=row.closed_at,
            closed_price=row.closed_price,
            created_at=row.created_at,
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


class EquityPointDTO(BaseModel):
    """One point on the equity curve. `equity = balance + profit_loss`."""

    synced_at: datetime
    equity: Decimal
    balance: Decimal
    profit_loss: Decimal

    @field_serializer("equity", "balance", "profit_loss")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class EpicStatsDTO(BaseModel):
    """All-time stats for one Capital.com epic.

    Composed at the dashboard layer from `analysis` (signals_count via
    `signal_ids_by_epic`) and `execution` (intents/filled/closed/wins/losses
    via `execution_stats_for_signal_ids`) so neither module reads the other's
    tables (ADR-0003). Rates are `None` when their denominator is zero so the
    UI can render "—" instead of NaN.
    """

    epic: str
    signals_count: int
    intents_count: int
    filled: int
    closed: int
    wins: int
    losses: int
    realized: Decimal
    execution_rate: float | None
    win_rate: float | None

    @field_serializer("realized")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class RunSummaryDTO(BaseModel):
    """One row in the dashboard runs table."""

    id: int
    started_at: datetime
    finished_at: datetime | None
    status: str
    error: str | None


class RunDetailDTO(BaseModel):
    """Full drill-down for one orchestrator run.

    Composed at the dashboard layer from `orchestrator` (base fields),
    `analysis` (news/signals/cost), and `execution` (trade outcomes) so each
    module keeps ownership of its own tables (ADR-0003).

    `execution_rate` = filled / signals_count when signals_count > 0 else None.
    `win_rate` = wins / closed when closed > 0 else None.
    """

    id: int
    started_at: datetime
    finished_at: datetime | None
    status: str
    error: str | None
    news_count: int
    signals_count: int
    llm_calls_count: int
    cost_usd_total: Decimal
    intents_count: int
    filled: int
    closed: int
    wins: int
    losses: int
    realized: Decimal
    execution_rate: float | None
    win_rate: float | None

    @field_serializer("cost_usd_total", "realized")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class PnlBucketDTO(BaseModel):
    """Realized P&L for one time bucket (month or year)."""

    bucket_start: datetime
    realized: Decimal
    wins: int
    losses: int
    closed: int

    @field_serializer("realized")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class PnlSeriesDTO(BaseModel):
    """JSON shape for GET /api/dashboard/pnl.

    `grain` is echoed back so the frontend can label bars without re-deriving.
    `buckets` are oldest-first; totals are convenience sums across the whole
    series (independent of the bucket grain).
    """

    grain: str
    buckets: list[PnlBucketDTO]
    total_realized: Decimal
    total_wins: int
    total_losses: int
    total_closed: int

    @field_serializer("total_realized")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class EquitySeriesDTO(BaseModel):
    """JSON shape for GET /api/dashboard/equity.

    `points` are the in-window snapshots ordered oldest-first (chart series).
    `ath` / `atl` are all-time extremes computed across the full history,
    independent of the window — so the dashboard can show "+€12.40 above ATL"
    even when the visible window only spans the last 24h.
    """

    currency: str | None
    points: list[EquityPointDTO]
    ath: Decimal | None = Field(description="All-time highest equity")
    atl: Decimal | None = Field(description="All-time lowest equity")
    ath_at: datetime | None
    atl_at: datetime | None
    current: Decimal | None

    @field_serializer("ath", "atl", "current")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)
