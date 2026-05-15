"""In-memory progress state for the hourly chain.

Single-process, single-run: `run_hourly_chain` updates this as it advances;
GET /api/orchestrator/progress reads it. Resets on process restart. Not durable
by design — it's a live UI affordance, not an audit trail (ADR-0016).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

Phase = Literal["idle", "fetching_news", "analyzing", "done", "failed"]

# Feed snippets are a glanceable UI affordance, not the full article — cap them.
_SNIPPET_MAX = 280
# Tail of finished items kept in memory; an unbounded run can process thousands
# of news, so the feed is a bounded ring buffer (newest-first).
_FEED_MAX = 1000


@dataclass
class FeedItem:
    """One news item moving through Phase 2 analysis. `result` is None while the
    item is in flight, then the signal verdict (e.g. ``"BUY 0.80"``) or a
    rejection label (``"irrelevant"`` / ``"error"``) once analysis finishes."""

    news_id: int
    title: str
    snippet: str
    result: str | None = None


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

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_STATE = ProgressState()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def start() -> None:
    global _STATE
    _STATE = ProgressState(
        running=True,
        phase="fetching_news",
        started_at=_now(),
    )


def set_phase(phase: Phase) -> None:
    _STATE.phase = phase


def set_total(total: int) -> None:
    _STATE.total = total
    _STATE.done = 0


def increment(*, signal_created: bool = False) -> None:
    _STATE.done += 1
    if signal_created:
        _STATE.signals_created += 1


def set_current(news_id: int, title: str, snippet: str) -> None:
    """Mark the news item analysis is working on right now (result not yet known)."""
    _STATE.current = FeedItem(
        news_id=news_id,
        title=title,
        snippet=snippet[:_SNIPPET_MAX],
    )


def finish_item(result: str) -> None:
    """Stamp the current item with its verdict and push it onto the feed.

    No-op if there is no current item — a defensive guard so callers don't have
    to pair every `finish_item` with a `set_current`.
    """
    if _STATE.current is None:
        return
    _STATE.current.result = result
    _STATE.feed.insert(0, _STATE.current)
    del _STATE.feed[_FEED_MAX:]
    _STATE.current = None


def finish() -> None:
    _STATE.running = False
    _STATE.phase = "done"
    _STATE.finished_at = _now()
    _STATE.current = None


def fail(error: str) -> None:
    _STATE.running = False
    _STATE.phase = "failed"
    _STATE.finished_at = _now()
    _STATE.error = error
    _STATE.current = None


def snapshot() -> dict[str, Any]:
    return _STATE.as_dict()


def is_running() -> bool:
    return _STATE.running
