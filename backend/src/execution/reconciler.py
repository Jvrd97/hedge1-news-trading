"""Reconcile broker-side trade closures back into our `trades` table.

`execute()` (slice #1) drives a trade through PENDING -> SENT -> CONFIRMED.
A CONFIRMED row stays that way forever in the FSM — it cannot transition to
"closed", because Capital.com closes positions server-side (stop-loss,
take-profit, or manual UI) without telling us synchronously.

This module periodically diffs our CONFIRMED-and-not-closed trades against
the broker's `/positions` list. Any trade whose `broker_order_id` is no
longer open on the broker is closed, and its close price/time are recovered
from `/history/activity`. Each close is one short transaction (ADR-0011).

Designed to run via `hedge1-cli reconcile-trades` on an external cron
(ADR-0010). Idempotent: re-running after every trade is reconciled is a no-op.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from src.execution import repo
from src.execution.models import Trade
from src.shared.clients.capital_com import ActivityEntry, CapitalClient

logger = logging.getLogger(__name__)

# Look back this far before the oldest open trade when fetching activity.
# Covers clock skew + the case where a close lands a few seconds after the
# trade itself but before reconcile fires.
_ACTIVITY_LOOKBACK_PADDING = timedelta(minutes=5)

# Capital.com `/history/activity` caps a single request to a 24h window
# (`error.invalid.daterange` for wider). Stay safely under that to support
# trades older than a day.
_ACTIVITY_CHUNK = timedelta(hours=23, minutes=55)


@dataclass(frozen=True)
class ReconcileResult:
    """Outcome of one reconcile run, returned to the CLI / caller for logging."""

    checked: int
    closed: int
    unresolved: int  # trades missing from /positions but no CLOSED activity yet


async def reconcile_open_trades(
    session: AsyncSession,
    capital: CapitalClient,
) -> ReconcileResult:
    """Sync broker-side closures into our `trades` table.

    Strategy:
      1. Load our CONFIRMED-and-not-closed trades (`broker_order_id IS NOT NULL`).
      2. Fetch `/positions` once — set of deal_ids still open at the broker.
      3. For trades whose deal_id is no longer open, fetch `/history/activity`
         since the oldest such trade's `created_at` and find each one's
         `type=POSITION, status=CLOSED` entry — that carries `level` (close
         price) and `dateUTC` (close time).
      4. UPDATE each in its own short transaction.
    """
    pending = await repo.list_trades_pending_close_check(session)
    if not pending:
        return ReconcileResult(checked=0, closed=0, unresolved=0)

    open_deal_ids = {p.deal_id for p in await capital.get_open_positions()}

    # We need activity for two reasons:
    #  (1) to bridge stored working-order ids → position dealIds when deciding
    #      whether a trade is *still open* at the broker (slice #1 stored the
    #      working-order id, but `/positions` returns the position dealId);
    #  (2) to find the close `level` + timestamp for trades that ARE closed.
    # Fetch once, covering the oldest pending trade with a safety margin.
    oldest_pending = min(t.created_at for t in pending) - _ACTIVITY_LOOKBACK_PADDING
    activity = await _fetch_activity_chunked(
        capital, from_dt=_as_utc(oldest_pending)
    )
    position_events = [
        e for e in activity if e.type == "POSITION" and e.status == "ACCEPTED"
    ]

    # Working-order ids that belong to currently-open positions. A pending
    # trade whose stored id matches one of these is still open (legacy slice #1
    # storage), even though it doesn't appear directly in `open_deal_ids`.
    open_working_order_ids = {
        e.working_order_id
        for e in position_events
        if e.deal_id in open_deal_ids
        and e.source == "USER"  # open event, not the daily SWAP charge
        and e.working_order_id is not None
    }

    closed_trades = [
        t
        for t in pending
        if t.broker_order_id not in open_deal_ids
        and t.broker_order_id not in open_working_order_ids
    ]
    if not closed_trades:
        logger.info(
            "reconcile_no_closures checked=%d open_at_broker=%d",
            len(pending),
            len(open_deal_ids),
        )
        return ReconcileResult(checked=len(pending), closed=0, unresolved=0)

    closed_count = 0
    unresolved = 0
    for trade in closed_trades:
        close = _find_close_for_trade(
            position_events,
            stored_id=trade.broker_order_id or "",
            open_direction=trade.direction,
            opened_at=_as_utc(trade.created_at),
        )
        if close is None:
            unresolved += 1
            logger.warning(
                "reconcile_close_unresolved trade_id=%d stored_id=%s "
                "-- no close activity yet, will retry next tick",
                trade.id,
                trade.broker_order_id,
            )
            continue
        await _commit_close(
            session,
            trade=trade,
            closed_at=_as_utc(close.date_utc),
            closed_price=close.level,  # type: ignore[arg-type]
        )
        closed_count += 1
        logger.info(
            "reconcile_trade_closed trade_id=%d stored_id=%s position_id=%s "
            "source=%s close_price=%s closed_at=%s",
            trade.id,
            trade.broker_order_id,
            close.deal_id,
            close.source,
            close.level,
            close.date_utc.isoformat(),
        )

    return ReconcileResult(
        checked=len(pending), closed=closed_count, unresolved=unresolved
    )


async def _fetch_activity_chunked(
    capital: CapitalClient,
    *,
    from_dt: datetime,
) -> list[ActivityEntry]:
    """Walk `/history/activity` in 24h chunks from `from_dt` to now.

    Capital.com rejects single requests spanning >24h (`error.invalid.daterange`),
    so when the oldest pending trade is older than a day we issue multiple
    sequential requests and concatenate.
    """
    now = datetime.now(UTC)
    all_entries: list[ActivityEntry] = []
    cursor = from_dt
    while cursor < now:
        chunk_end = min(cursor + _ACTIVITY_CHUNK, now)
        entries = await capital.get_account_activity(
            from_dt=cursor, to_dt=chunk_end
        )
        all_entries.extend(entries)
        cursor = chunk_end
    return all_entries


def _find_close_for_trade(
    position_events: list[ActivityEntry],
    *,
    stored_id: str,
    open_direction: str,
    opened_at: datetime,
) -> ActivityEntry | None:
    """Locate the close-activity row for one trade in two tiers.

    Capital.com emits `type=POSITION, status=ACCEPTED` for BOTH the open and
    the close — the close just has a later timestamp, the opposite
    `details.direction`, and `source` in {SL, TP, USER} (or similar). It does
    NOT emit a `status=CLOSED` row.

    Matching is tricky because slice #1 stored the *working order* dealId
    returned by `/confirms` as `broker_order_id`, NOT the *position* dealId
    that POSITION rows carry. Two-tier lookup handles both worlds:

    Tier 1 (legacy / slice #1 rows): scan POSITION-open rows whose
    `details.workingOrderId` equals our stored id — that gives us the
    position dealId, then look for a later close on that position.

    Tier 2 (post-fix rows that store position dealId directly): a direct
    match on `dealId` against our stored id.

    Either way, the close is the latest POSITION row for that position id
    with `direction` opposite to `open_direction` and a timestamp after the
    open.
    """
    position_deal_id = _resolve_position_deal_id(
        position_events, stored_id=stored_id
    )
    if position_deal_id is None:
        return None
    close_direction = _opposite(open_direction)
    candidates = [
        e
        for e in position_events
        if e.deal_id == position_deal_id
        and e.direction == close_direction
        and e.level is not None
        and _as_utc(e.date_utc) > opened_at
    ]
    return max(candidates, key=lambda e: e.date_utc, default=None)


def _resolve_position_deal_id(
    position_events: list[ActivityEntry], *, stored_id: str
) -> str | None:
    """Return the position dealId for the trade we stored as `stored_id`.

    Direct match first (post-fix trades); fall back to the workingOrderId
    bridge (slice #1 trades) by scanning open rows.
    """
    direct = next(
        (e for e in position_events if e.deal_id == stored_id), None
    )
    if direct is not None:
        return direct.deal_id
    bridge = next(
        (
            e
            for e in position_events
            if e.working_order_id == stored_id and e.deal_id is not None
        ),
        None,
    )
    return bridge.deal_id if bridge is not None else None


def _opposite(direction: str) -> str:
    """Capital.com closes a SELL with a BUY and vice versa — that's how a
    position is netted out. The close activity's `details.direction` is the
    *closing* side, not the original."""
    if direction == "BUY":
        return "SELL"
    if direction == "SELL":
        return "BUY"
    return direction


def _as_utc(dt: datetime) -> datetime:
    """Capital.com sends UTC timestamps with no tzinfo — attach UTC explicitly
    so downstream `DateTime(timezone=True)` rows compare correctly."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def _commit_close(
    session: AsyncSession,
    *,
    trade: Trade,
    closed_at: datetime,
    closed_price: Decimal,
) -> None:
    """One trade, one short transaction (ADR-0011)."""
    await repo.mark_trade_closed(
        session,
        trade_id=trade.id,
        closed_at=closed_at,
        closed_price=closed_price,
    )
    await session.commit()
