"""Unit: scheduler timing math + tick error handling. Pure, zero I/O.

The scheduler is timing-only (ADR-0021) — all business logic and the advisory
lock live inside `run_hourly_chain`. So the only things to prove here are: the
cron expression is correct, the sleep interval is computed correctly, and a
failing tick never escapes the loop.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from src.scheduler.main import (
    CRON_EXPR,
    _run_tick,
    run_scheduler,
    seconds_until_next_tick,
)


def test_cron_expr_is_every_six_hours_utc_aligned() -> None:
    # 00/06/12/18 UTC — the consilium-01 cadence.
    assert CRON_EXPR == "0 */6 * * *"


def test_seconds_until_next_tick_between_slots() -> None:
    # 14:30 UTC: next firing is 18:00 UTC → 3.5h = 12600s.
    now = datetime(2026, 5, 14, 14, 30, 0, tzinfo=UTC)
    assert seconds_until_next_tick(now) == 12600.0


def test_seconds_until_next_tick_is_strictly_future_on_a_slot() -> None:
    # Exactly on a slot boundary: next firing is +6h, never 0 — otherwise a
    # tick that finishes within the same second would re-fire.
    now = datetime(2026, 5, 14, 12, 0, 0, tzinfo=UTC)
    assert seconds_until_next_tick(now) == 6 * 3600.0


def test_seconds_until_next_tick_just_before_slot() -> None:
    now = datetime(2026, 5, 14, 17, 59, 59, tzinfo=UTC)
    assert seconds_until_next_tick(now) == 1.0


async def test_run_tick_invokes_hourly_chain() -> None:
    mock_chain = AsyncMock()
    with patch("src.scheduler.main.run_hourly_chain", mock_chain):
        await _run_tick()
    mock_chain.assert_awaited_once()


async def test_run_tick_swallows_exception() -> None:
    # A failing chain must not propagate — one bad tick cannot kill the loop.
    mock_chain = AsyncMock(side_effect=RuntimeError("boom"))
    with patch("src.scheduler.main.run_hourly_chain", mock_chain):
        await _run_tick()  # must not raise
    mock_chain.assert_awaited_once()


async def test_run_scheduler_runs_tick_between_sleeps() -> None:
    # Drive exactly one full iteration: sleep -> tick -> sleep, then bail out
    # via CancelledError on the second sleep so the infinite loop terminates.
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 2:
            raise asyncio.CancelledError

    mock_chain = AsyncMock()
    with (
        patch("src.scheduler.main.asyncio.sleep", fake_sleep),
        patch("src.scheduler.main.run_hourly_chain", mock_chain),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_scheduler()

    assert mock_chain.await_count == 1
    assert all(s > 0 for s in sleeps)
