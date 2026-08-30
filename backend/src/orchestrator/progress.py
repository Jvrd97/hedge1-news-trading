"""In-memory progress state for the hourly chain.

Single-process, single-run: `run_hourly_chain` updates this as it advances;
GET /api/orchestrator/progress reads it. Resets on process restart. Not durable
by design — it's a live UI affordance, not an audit trail (ADR-0016).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

Phase = Literal[
    "idle", "fetching_news", "analyzing", "synthesizing", "done", "failed"
]

# Feed snippets are a glanceable UI affordance, not the full article — cap them.
_SNIPPET_MAX = 280
# Tail of finished items kept in memory; an unbounded run can process thousands
# of news, so the feed is a bounded ring buffer (newest-first).
_FEED_MAX = 1000
# Live consilium transcript (consilium-07): bound the in-memory stream so a tick
# with many assets, each up to HARD_CAP_TURNS turns, can't grow the snapshot
# without limit. The full transcript still lands in the DB via _persist_synthesis.
_CONSILIUM_TURNS_MAX = 150
# Per-turn content shown live is a preview, not the archive — trim it.
_CONSILIUM_CONTENT_MAX = 500


@dataclass
class FeedItem:
    """One news item moving through Phase 2 analysis. `result` is None while the
    item is in flight, then the signal verdict (e.g. ``"BUY 0.80"``) or a
    rejection label (``"irrelevant"`` / ``"error"``) once analysis finishes.

    `asset` is the stage-1 classifier's pick (US500/GOLD/OIL_CRUDE) once
    classification finishes; None while in flight or when the news is
    irrelevant/uncategorized.

    The drill-down fields are populated by the orchestrator as each stage
    completes — None means "this stage didn't run for this news":
      filter_decision: relevant / irrelevant / filter_down_fail_closed / error
      filter_model: qwen2.5:3b-instruct | gpt-4o-mini
      filter_confidence: confidence emitted by the filter (0-1)
      classifier_direction / classifier_confidence: stage-1 verdict if the
        item was relevant and made it past the filter
    """

    news_id: int
    title: str
    snippet: str
    result: str | None = None
    asset: str | None = None
    filter_decision: str | None = None
    filter_model: str | None = None
    filter_confidence: float | None = None
    classifier_direction: str | None = None
    classifier_confidence: float | None = None


SynthStatus = Literal[
    "pending", "executed", "skipped_active", "skipped_other", "no_trade"
]


@dataclass
class SynthNewsRef:
    """One news item that fed into a synthesizer call, with its classifier
    verdict — shown in the drill-down dialog so the user can see *why* the
    synthesizer made its call."""

    news_id: int
    title: str
    direction: str
    confidence: float


@dataclass
class SynthSignal:
    """One stage-2 synthesizer verdict displayed in the per-tick footer.

    Every verdict lands here, NONE included: a consilium that deliberated for
    minutes and decided to stand aside is a result, and dropping it left the
    footer claiming the synth phase produced nothing.

    `status` starts as "pending" when the synthesizer creates the signal and is
    flipped by the orchestrator after Phase 3 runs risk/execution on it:
    `executed` (intent + order placed), `skipped_active` (an open trade already
    exists for the asset — ADR-0020 guard), or `skipped_other` (any other
    risk-side rejection: size, min-distance, missing prices, untradeable epic).
    A NONE verdict is recorded as `no_trade` and never reaches Phase 3.

    Drill-down fields (None when not applicable):
      rationale: full GPT-5.5 rationale text.
      entry_price / take_profit_price / stop_loss_price: absolute prices on
        the linked signal row (ADR-0023).
      news_pack: classified news items that fed the synthesizer prompt.
      weighted_vote: human-readable BUY vs SELL confidence summary.
      rsi / sma: indicator values passed into the prompt.
    """

    asset: str
    # None = the consilium decided to stand aside on this asset.
    direction: str | None
    confidence: float | None
    signal_id: int | None = None
    status: SynthStatus = "pending"
    rationale: str | None = None
    entry_price: float | None = None
    take_profit_price: float | None = None
    stop_loss_price: float | None = None
    news_pack: list[SynthNewsRef] = field(default_factory=list)
    weighted_vote: str | None = None
    rsi: float | None = None
    sma: float | None = None


@dataclass
class ConsiliumTurn:
    """One live consilium chat turn streamed during an active tick.

    Mirrors the persisted `consilium_turns` row but trimmed for the progress
    snapshot: `content` is capped at `_CONSILIUM_CONTENT_MAX`. `asset` ties the
    turn to the synthesis under discussion so the UI can group by instrument.
    """

    asset: str
    turn_idx: int
    agent: str
    role: str
    content: str
    model: str


@dataclass
class ConsiliumVerdict:
    """One agent's final verdict streamed live during the vote round.

    `has_veto` reflects the moderator's view at stream time (False until the
    aggregator stamps the veto); the persisted DecisionSidePanel carries the
    authoritative flag once the run finishes.
    """

    asset: str
    agent: str
    direction: str | None
    confidence: float | None
    has_veto: bool


@dataclass
class ProgressCounters:
    """Atomic-enough counters for one parallel wave (analysis slice 2).

    All three writers are coroutines on the same event loop, so non-atomic
    `+= 1` is safe — there's no thread interleaving and no `await` between
    read and write. `in_flight` is derived so it can never drift.
    """

    started: int = 0
    completed: int = 0
    failed: int = 0

    @property
    def in_flight(self) -> int:
        return self.started - self.completed - self.failed

    def as_dict(self) -> dict[str, int]:
        return {
            "started": self.started,
            "completed": self.completed,
            "failed": self.failed,
            "in_flight": self.in_flight,
        }


@dataclass
class ProgressState:
    running: bool = False
    phase: Phase = "idle"
    done: int = 0
    total: int = 0
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None
    signals_created: int = 0
    current: FeedItem | None = None
    feed: list[FeedItem] = field(default_factory=list)
    synth_signals: list[SynthSignal] = field(default_factory=list)
    # Stepper UI: per-phase ISO start timestamp and finished duration in
    # seconds. A phase appears in `phase_started_at` once entered, and in
    # `phase_durations` once the next phase is set (or the run finishes/fails).
    phase_started_at: dict[str, str] = field(default_factory=dict)
    phase_durations: dict[str, float] = field(default_factory=dict)
    # Tradeable-epics set the orchestrator captured at the start of this tick
    # (capital_com_epics.tradeable=true). UI renders one column per entry plus
    # an "Other" bucket for irrelevant / unclassified news.
    classifier_assets: list[str] = field(default_factory=list)
    # Wave-1 (filter+classify) parallel-fan-out counters — slice 2 of
    # analysis-async-parallelization replaces the per-item `set_current` /
    # `finish_item` flow with these. UI renders e.g.
    # "Stage 1: 34/50 ok, 2 failed, 14 in flight".
    wave1: ProgressCounters = field(default_factory=ProgressCounters)
    # Wave-2 (synthesizer) in-flight asset names — slice 3 of
    # analysis-async-parallelization. Coroutines add their asset on entry and
    # remove on exit; the dashboard renders the set as sorted chips
    # ("Synthesizing: GOLD, US500"). Tracked as a set so duplicate adds are
    # idempotent and the rendered list is stable.
    wave2_in_flight: set[str] = field(default_factory=set)
    # Live consilium transcript (consilium-07): bounded ring buffers, oldest
    # first, fed by the moderator's on_turn / on_verdict observers via the
    # orchestrator. Serialized as-is (asdict handles the nested dataclasses).
    consilium_turns: list[ConsiliumTurn] = field(default_factory=list)
    consilium_verdicts: list[ConsiliumVerdict] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # asdict() can't see derived properties; inject in_flight explicitly.
        d["wave1"] = self.wave1.as_dict()
        # Stable, JSON-friendly rendering for the UI: sorted list instead of
        # an order-dependent set serialization.
        d["wave2_in_flight"] = sorted(self.wave2_in_flight)
        return d


_STATE = ProgressState()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _seal_current_phase() -> None:
    """Stamp the duration of the currently-running phase, if any.

    Called whenever the phase transitions (set_phase / finish / fail) so the
    UI can render "1.2s" under each completed step.
    """
    current = _STATE.phase
    started = _STATE.phase_started_at.get(current)
    if started is None:
        return
    elapsed = (datetime.now(UTC) - datetime.fromisoformat(started)).total_seconds()
    _STATE.phase_durations[current] = elapsed


def start() -> None:
    global _STATE
    _STATE = ProgressState(
        running=True,
        phase="fetching_news",
        started_at=_now(),
    )
    _STATE.phase_started_at["fetching_news"] = _STATE.started_at or _now()


def set_phase(phase: Phase) -> None:
    if phase == _STATE.phase:
        return
    _seal_current_phase()
    _STATE.phase = phase
    _STATE.phase_started_at[phase] = _now()


def set_classifier_assets(assets: list[str]) -> None:
    """Stamp the per-tick tradeable-epics set so the UI can render columns
    dynamically (one per asset + "Other"). Safe to call multiple times in
    the same tick — just overwrites."""
    _STATE.classifier_assets = list(assets)


def set_total(total: int) -> None:
    _STATE.total = total
    _STATE.done = 0


def increment(*, signal_created: bool = False) -> None:
    _STATE.done += 1
    if signal_created:
        _STATE.signals_created += 1


def record_synth_signal(
    asset: str,
    direction: str | None,
    confidence: float | None,
    *,
    signal_id: int | None = None,
    rationale: str | None = None,
    entry_price: float | None = None,
    take_profit_price: float | None = None,
    stop_loss_price: float | None = None,
    news_pack: list[SynthNewsRef] | None = None,
    weighted_vote: str | None = None,
    rsi: float | None = None,
    sma: float | None = None,
) -> None:
    """Append one stage-2 verdict; bump `signals_created` for BUY/SELL only.

    The synthesizer is the true source of signals (ADR-0024) — Phase 2's
    classifier no longer increments this. A NONE verdict is recorded too (so
    the footer shows what the consilium deliberated on) but does not count as
    a signal.

    `signal_id` is the DB id of the persisted `signals` row, used by
    `update_synth_status` to retroactively stamp the Phase 3 outcome.
    All other kwargs are drill-down context for the dialog.
    """
    _STATE.synth_signals.append(
        SynthSignal(
            asset=asset,
            direction=direction,
            confidence=confidence,
            signal_id=signal_id,
            rationale=rationale,
            entry_price=entry_price,
            take_profit_price=take_profit_price,
            stop_loss_price=stop_loss_price,
            news_pack=news_pack or [],
            weighted_vote=weighted_vote,
            rsi=rsi,
            sma=sma,
            status="no_trade" if direction is None else "pending",
        )
    )
    if direction is not None:
        _STATE.signals_created += 1


def update_synth_status(signal_id: int, status: SynthStatus) -> None:
    """Stamp the Phase 3 outcome on the matching SynthSignal.

    No-op when the signal is not in the current tick's footer (e.g. a leftover
    signal from a previous tick being processed now). Matches the first entry
    by `signal_id`.
    """
    for entry in _STATE.synth_signals:
        if entry.signal_id == signal_id:
            entry.status = status
            return


def wave1_start_item() -> None:
    """Bump `wave1.started` as a per-item coroutine enters the wave.

    Slice 2: replaces the old `set_current` per-item slot. Multiple
    coroutines call this concurrently — safe under asyncio since `+= 1`
    completes without an await.
    """
    _STATE.wave1.started += 1


def wave1_record_item(
    news_id: int,
    title: str,
    snippet: str,
    result: str,
    *,
    failed: bool = False,
    asset: str | None = None,
    filter_decision: str | None = None,
    filter_model: str | None = None,
    filter_confidence: float | None = None,
    classifier_direction: str | None = None,
    classifier_confidence: float | None = None,
) -> None:
    """Record one completed wave-1 item: bump counters + append a feed entry.

    Slice 2 replacement for the `set_current` -> `finish_item` protocol; the
    `current` slot is no longer meaningful under parallel fan-out (multiple
    coroutines would trample each other). Counters become the live progress
    affordance; the feed retains per-item drill-down for the UI.
    """
    if failed:
        _STATE.wave1.failed += 1
    else:
        _STATE.wave1.completed += 1
    _STATE.feed.insert(
        0,
        FeedItem(
            news_id=news_id,
            title=title,
            snippet=snippet[:_SNIPPET_MAX],
            result=result,
            asset=asset,
            filter_decision=filter_decision,
            filter_model=filter_model,
            filter_confidence=filter_confidence,
            classifier_direction=classifier_direction,
            classifier_confidence=classifier_confidence,
        ),
    )
    del _STATE.feed[_FEED_MAX:]


def wave2_start(asset: str) -> None:
    """Mark `asset` as in-flight in the stage-2 synth wave.

    Multiple coroutines call this concurrently — safe under asyncio since
    `set.add` completes without an await.
    """
    _STATE.wave2_in_flight.add(asset)


def wave2_finish(asset: str) -> None:
    """Remove `asset` from the wave-2 in-flight set."""
    _STATE.wave2_in_flight.discard(asset)


def consilium_turn_recorded(
    asset: str,
    *,
    turn_idx: int,
    agent: str,
    role: str,
    content: str,
    model: str,
) -> None:
    """Append one live consilium chat turn to the bounded stream.

    Called from the orchestrator's `on_turn` observer (which the moderator
    fires synchronously after each turn). Oldest entries are evicted past
    `_CONSILIUM_TURNS_MAX` so the snapshot stays bounded across assets.
    """
    _STATE.consilium_turns.append(
        ConsiliumTurn(
            asset=asset,
            turn_idx=turn_idx,
            agent=agent,
            role=role,
            content=content[:_CONSILIUM_CONTENT_MAX],
            model=model,
        )
    )
    del _STATE.consilium_turns[:-_CONSILIUM_TURNS_MAX]


def consilium_verdict_recorded(
    asset: str,
    *,
    agent: str,
    direction: str | None,
    confidence: float | None,
    has_veto: bool,
) -> None:
    """Append one live consilium final verdict to the bounded stream."""
    _STATE.consilium_verdicts.append(
        ConsiliumVerdict(
            asset=asset,
            agent=agent,
            direction=direction,
            confidence=confidence,
            has_veto=has_veto,
        )
    )
    del _STATE.consilium_verdicts[:-_CONSILIUM_TURNS_MAX]


def finish() -> None:
    _seal_current_phase()
    _STATE.running = False
    _STATE.phase = "done"
    _STATE.finished_at = _now()
    _STATE.current = None


def fail(error: str) -> None:
    _seal_current_phase()
    _STATE.running = False
    _STATE.phase = "failed"
    _STATE.finished_at = _now()
    _STATE.error = error
    _STATE.current = None


def snapshot() -> dict[str, Any]:
    return _STATE.as_dict()


def is_running() -> bool:
    return _STATE.running
