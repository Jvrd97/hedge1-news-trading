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


@dataclass
class FeedItem:
    """One news item moving through Phase 2 analysis. `result` is None while the
    item is in flight, then the signal verdict (e.g. ``"BUY 0.80"``) or a
    rejection label (``"irrelevant"`` / ``"error"``) once analysis finishes.

    `asset` is the stage-1 classifier's pick (US500/GOLD/OIL_CRUDE) once
    classification finishes; None while in flight or when the news is
    irrelevant/uncategorized."""

    news_id: int
    title: str
    snippet: str
    result: str | None = None
    asset: str | None = None


SynthStatus = Literal["pending", "executed", "skipped_active", "skipped_other"]


@dataclass
class SynthSignal:
    """One stage-2 synthesizer verdict displayed in the per-tick footer.

    Only BUY/SELL entries land here — NONE verdicts are silently dropped so the
    footer is a glanceable summary of what the tick actually trades on.

    `status` starts as "pending" when the synthesizer creates the signal and is
    flipped by the orchestrator after Phase 3 runs risk/execution on it:
    `executed` (intent + order placed), `skipped_active` (an open trade already
    exists for the asset — ADR-0020 guard), or `skipped_other` (any other
    risk-side rejection: size, min-distance, missing prices, untradeable epic).
    """

    asset: str
    direction: str
    confidence: float
    signal_id: int | None = None
    status: SynthStatus = "pending"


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

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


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


def set_total(total: int) -> None:
    _STATE.total = total
    _STATE.done = 0


def increment(*, signal_created: bool = False) -> None:
    _STATE.done += 1
    if signal_created:
        _STATE.signals_created += 1


def record_synth_signal(
    asset: str,
    direction: str,
    confidence: float,
    *,
    signal_id: int | None = None,
) -> None:
    """Append one stage-2 verdict and bump the signals_created counter.

    The synthesizer is the true source of signals (ADR-0024) — Phase 2's
    classifier no longer increments this. NONE verdicts should not be recorded.

    `signal_id` is the DB id of the persisted `signals` row, used by
    `update_synth_status` to retroactively stamp the Phase 3 outcome.
    """
    _STATE.synth_signals.append(
        SynthSignal(
            asset=asset,
            direction=direction,
            confidence=confidence,
            signal_id=signal_id,
        )
    )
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


def set_current(news_id: int, title: str, snippet: str) -> None:
    """Mark the news item analysis is working on right now (result not yet known)."""
    _STATE.current = FeedItem(
        news_id=news_id,
        title=title,
        snippet=snippet[:_SNIPPET_MAX],
    )


def finish_item(result: str, *, asset: str | None = None) -> None:
    """Stamp the current item with its verdict and push it onto the feed.

    No-op if there is no current item — a defensive guard so callers don't have
    to pair every `finish_item` with a `set_current`.
    """
    if _STATE.current is None:
        return
    _STATE.current.result = result
    _STATE.current.asset = asset
    _STATE.feed.insert(0, _STATE.current)
    del _STATE.feed[_FEED_MAX:]
    _STATE.current = None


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
