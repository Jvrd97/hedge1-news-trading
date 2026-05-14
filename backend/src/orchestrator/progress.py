"""In-memory progress state for the hourly chain.

Single-process, single-run: `run_hourly_chain` updates this as it advances;
GET /api/orchestrator/progress reads it. Resets on process restart. Not durable
by design — it's a live UI affordance, not an audit trail (ADR-0016).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal

Phase = Literal["idle", "fetching_news", "analyzing", "done", "failed"]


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


def finish() -> None:
    _STATE.running = False
    _STATE.phase = "done"
    _STATE.finished_at = _now()


def fail(error: str) -> None:
    _STATE.running = False
    _STATE.phase = "failed"
    _STATE.finished_at = _now()
    _STATE.error = error


def snapshot() -> dict[str, Any]:
    return _STATE.as_dict()


def is_running() -> bool:
    return _STATE.running
