from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from src.analysis.api import (
    ChainClassification,
    ConsiliumTurnRow,
    ConsiliumVerdictRow,
    LLMCallWithNews,
    PeriodStats,
    RejectedSynthesisRow,
    SignalWithNews,
    SynthesisDetail,
    SynthesisSummary,
)
from src.execution.api import TradeDTO as TradeRecord
from src.execution.api import TradeMarkerDTO as TradeMarker
from src.news.api import News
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
    # Chart deep-link context. NULL on legacy signals predating the synth split.
    run_id: int | None = None
    synthesis_id: int | None = None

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
            run_id=row.run_id,
            synthesis_id=row.synthesis_id,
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
    prompt_text: list[dict[str, Any]] | None = None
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
            prompt_text=row.prompt_text,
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
    # Today's metered spend against the daily cap (ADR-0015 promised this on
    # the dashboard; until now the only signal of exhaustion was a tick dying).
    # Both are strings: Decimal money must not round-trip through a float.
    spent_today_usd: str
    daily_budget_usd: str

    @classmethod
    def from_row(
        cls,
        stats: PeriodStats,
        *,
        spent_today_usd: Decimal,
        daily_budget_usd: Decimal,
    ) -> PeriodStatsDTO:
        return cls(
            spent_today_usd=str(spent_today_usd),
            daily_budget_usd=str(daily_budget_usd),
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


# ── Chart endpoints (slice: chart-tracer-executed-trade-context) ─────────────


class ChartCandleDTO(BaseModel):
    """One OHLC bar for the chart route. Mid-price (bid+ask)/2.

    Times are UTC. Prices serialize as strings to avoid float drift.
    """

    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    @field_serializer("open", "high", "low", "close")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class ChartCandlesDTO(BaseModel):
    """Response of GET /api/dashboard/chart/candles.

    `epic` echoes the resolved Capital.com epic so the frontend can render
    "no data" when an asset has no mapping. `bars` is empty when the broker
    returned no data for the window or the asset is unmapped.
    """

    asset: str
    epic: str | None
    resolution: str
    bars: list[ChartCandleDTO]


class ChartMarkerDTO(BaseModel):
    """One executed trade reduced to chart-overlay fields.

    `sl_price` / `tp_price` come from the broker-confirmed trade row and drive
    the chart's horizontal SL/TP lines. `signal_entry_price_estimate` is the
    LLM-emitted estimate at synthesis time — paired with `entry_price` it
    gives the slippage delta the operator sees in the side panel. NULL on
    pre-migration-0009 signals.
    """

    trade_id: int
    intent_id: int
    signal_id: int
    synthesis_id: int | None
    asset: str
    direction: str
    entry_ts: datetime
    entry_price: Decimal
    sl_price: Decimal
    tp_price: Decimal
    signal_entry_price_estimate: Decimal | None
    exit_ts: datetime | None
    exit_price: Decimal | None

    @field_serializer("entry_price", "sl_price", "tp_price")
    def _required_to_str(self, value: Decimal) -> str:
        return str(value)

    @field_serializer("exit_price", "signal_entry_price_estimate")
    def _opt_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_marker(
        cls,
        marker: TradeMarker,
        synthesis_id: int | None,
        signal_entry_price_estimate: Decimal | None,
    ) -> ChartMarkerDTO:
        return cls(
            trade_id=marker.trade_id,
            intent_id=marker.intent_id,
            signal_id=marker.signal_id,
            synthesis_id=synthesis_id,
            asset=marker.asset,
            direction=marker.direction,
            entry_ts=marker.entry_ts,
            entry_price=marker.entry_price,
            sl_price=marker.sl_price,
            tp_price=marker.tp_price,
            signal_entry_price_estimate=signal_entry_price_estimate,
            exit_ts=marker.exit_ts,
            exit_price=marker.exit_price,
        )


class ChartRejectedMarkerDTO(BaseModel):
    """One synthesizer-NONE row plotted on the chart as a rejected decision.

    Distinct shape from `ChartMarkerDTO` because there is no executed trade
    behind it — no entry price, no SL/TP, no slippage. Lets the frontend
    render a different glyph (◇) without inspecting nullable fields.
    """

    synthesis_id: int
    asset: str
    direction: str | None
    confidence: Decimal | None
    decision_ts: datetime

    @field_serializer("confidence")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_row(cls, row: RejectedSynthesisRow) -> ChartRejectedMarkerDTO:
        return cls(
            synthesis_id=row.synthesis_id,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            decision_ts=row.decision_ts,
        )


class ChartMarkersDTO(BaseModel):
    asset: str
    markers: list[ChartMarkerDTO]
    # Synthesizer-NONE rows for the same asset+window. Empty list when no
    # rejected decisions exist; never null so the frontend can skip a check.
    rejected: list[ChartRejectedMarkerDTO] = []


class ChartSynthesisDTO(BaseModel):
    """Synthesis row + its linked signal (TP/SL, reasoning) for the side panel."""

    synthesis_id: int
    tick_id: int
    asset: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    model: str
    created_at: datetime
    signal_id: int | None
    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    take_profit_pct: Decimal | None
    stop_loss_pct: Decimal | None
    entry_price_estimate: Decimal | None
    reasoning: str | None
    degraded: bool = False
    degraded_reason: str | None = None
    prompt_text: list[dict[str, Any]] | None = None

    @field_serializer(
        "confidence",
        "take_profit_price",
        "stop_loss_price",
        "take_profit_pct",
        "stop_loss_pct",
        "entry_price_estimate",
    )
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_detail(cls, detail: SynthesisDetail) -> ChartSynthesisDTO:
        return cls(
            synthesis_id=detail.synthesis_id,
            tick_id=detail.tick_id,
            asset=detail.asset,
            direction=detail.direction,
            confidence=detail.confidence,
            rationale=detail.rationale,
            model=detail.model,
            created_at=detail.created_at,
            signal_id=detail.signal_id,
            take_profit_price=detail.signal_take_profit_price,
            stop_loss_price=detail.signal_stop_loss_price,
            take_profit_pct=detail.signal_take_profit_pct,
            stop_loss_pct=detail.signal_stop_loss_pct,
            entry_price_estimate=detail.signal_entry_price_estimate,
            reasoning=detail.signal_reasoning,
            degraded=detail.degraded,
            degraded_reason=detail.degraded_reason,
            prompt_text=detail.prompt_text,
        )


class ChartTradeOutcomeDTO(BaseModel):
    """Trade outcome for the side panel — entry/exit/P&L only."""

    trade_id: int
    intent_id: int
    status: str
    direction: str
    size: Decimal
    entry_price: Decimal
    exit_ts: datetime | None
    exit_price: Decimal | None
    pnl: Decimal | None

    @field_serializer("size", "entry_price")
    def _required_to_str(self, value: Decimal) -> str:
        return str(value)

    @field_serializer("exit_price", "pnl")
    def _opt_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_trade(cls, trade: TradeRecord) -> ChartTradeOutcomeDTO:
        pnl: Decimal | None
        if trade.closed_price is None:
            pnl = None
        else:
            sign = Decimal("1") if trade.direction == "BUY" else Decimal("-1")
            pnl = (trade.closed_price - trade.entry_price_estimate) * trade.size * sign
        return cls(
            trade_id=trade.id,
            intent_id=trade.intent_id,
            status=trade.status.value,
            direction=trade.direction,
            size=trade.size,
            entry_price=trade.entry_price_estimate,
            exit_ts=trade.closed_at,
            exit_price=trade.closed_price,
            pnl=pnl,
        )


class ChartChainNewsDTO(BaseModel):
    """One news row in the chart decision-chain panel.

    Pared down from the full `NewsDTO` — the panel doesn't need scrape body
    or processed flag; titles + source + published_at is enough context.
    """

    id: int
    url: str
    title: str
    source: str
    published_at: datetime

    @classmethod
    def from_row(cls, row: News) -> ChartChainNewsDTO:
        return cls(
            id=row.id,
            url=row.url,
            title=row.title,
            source=row.source,
            published_at=row.published_at,
        )


class ChartChainClassificationDTO(BaseModel):
    """One `news_classifications` row for the chart decision-chain panel."""

    id: int
    news_id: int
    asset: str | None
    direction: str | None
    confidence: Decimal | None
    model: str
    raw_response: dict[str, Any]
    prompt_text: list[dict[str, Any]] | None = None
    created_at: datetime

    @field_serializer("confidence")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_row(cls, row: ChainClassification) -> ChartChainClassificationDTO:
        return cls(
            id=row.id,
            news_id=row.news_id,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            model=row.model,
            raw_response=row.raw_response,
            prompt_text=row.prompt_text,
            created_at=row.created_at,
        )


class ChartConsiliumTurnDTO(BaseModel):
    """One consilium_turns row exposed to the side panel transcript view."""

    turn_idx: int
    agent: str
    role: str
    content: str
    model: str
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal
    created_at: datetime

    @field_serializer("cost_usd")
    def _cost_to_str(self, value: Decimal) -> str:
        return str(value)

    @classmethod
    def from_row(cls, row: ConsiliumTurnRow) -> ChartConsiliumTurnDTO:
        return cls(
            turn_idx=row.turn_idx,
            agent=row.agent,
            role=row.role,
            content=row.content,
            model=row.model,
            tokens_in=row.tokens_in,
            tokens_out=row.tokens_out,
            cost_usd=row.cost_usd,
            created_at=row.created_at,
        )


class ChartConsiliumVerdictDTO(BaseModel):
    """One consilium_verdicts row exposed to the side panel verdicts view."""

    agent: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    has_veto: bool

    @field_serializer("confidence")
    def _confidence_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_row(cls, row: ConsiliumVerdictRow) -> ChartConsiliumVerdictDTO:
        return cls(
            agent=row.agent,
            direction=row.direction,
            confidence=row.confidence,
            rationale=row.rationale,
            has_veto=row.has_veto,
        )


class ChartAggregatedDecisionDTO(BaseModel):
    """The consilium's final decision derived from the three verdicts.

    `majority_agents` lists the agents whose vote matched the persisted
    direction (empty on a NONE / veto / scatter outcome). `has_veto` is true
    when any verdict carries the critic veto. Lets the UI show the trio plus
    the verdict that carried (or vetoed) the decision (consilium-04).
    """

    direction: str | None
    confidence: Decimal | None
    has_veto: bool
    majority_agents: list[str]

    @field_serializer("confidence")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def derive(
        cls,
        synthesis: ChartSynthesisDTO,
        verdicts: list[ChartConsiliumVerdictDTO],
    ) -> ChartAggregatedDecisionDTO:
        has_veto = any(v.has_veto for v in verdicts)
        majority = (
            [v.agent for v in verdicts if v.direction == synthesis.direction]
            if synthesis.direction is not None
            else []
        )
        return cls(
            direction=synthesis.direction,
            confidence=synthesis.confidence,
            has_veto=has_veto,
            majority_agents=majority,
        )


class ChartDecisionDTO(BaseModel):
    """Response of GET /api/dashboard/chart/decision/{synthesis_id}.

    `trade` is null when the synthesis produced no signal (NONE direction)
    or the signal never reached execution. `news` + `classifications` are the
    chain the synthesizer saw for this `(run, asset)` — both can be empty
    lists when nothing fed the synthesis (rare; possible on the very first
    tick before classifier output landed). `consilium_turns` and
    `consilium_verdicts` carry the transcript (consilium-02 scaffold);
    `aggregated_decision` is the derived majority/veto summary (consilium-04).
    """

    synthesis: ChartSynthesisDTO
    trade: ChartTradeOutcomeDTO | None
    news: list[ChartChainNewsDTO] = []
    classifications: list[ChartChainClassificationDTO] = []
    consilium_turns: list[ChartConsiliumTurnDTO] = []
    consilium_verdicts: list[ChartConsiliumVerdictDTO] = []
    aggregated_decision: ChartAggregatedDecisionDTO | None = None


class RunSynthesisDTO(BaseModel):
    """One `asset_synthesis` row reduced for the run-detail chart-link list.

    `direction` is null for synthesizer-NONE rows. `signal_id` is null on those
    too; populated only when the synthesis produced a downstream signal.
    """

    synthesis_id: int
    tick_id: int
    asset: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    signal_id: int | None
    created_at: datetime

    @field_serializer("confidence")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_row(cls, row: SynthesisSummary) -> RunSynthesisDTO:
        return cls(
            synthesis_id=row.synthesis_id,
            tick_id=row.tick_id,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            rationale=row.rationale,
            signal_id=row.signal_id,
            created_at=row.created_at,
        )
