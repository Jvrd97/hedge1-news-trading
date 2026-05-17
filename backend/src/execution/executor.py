"""ExecutionServiceImpl — drives a trade through the FSM against Capital.com.

FSM: ``PENDING -> SENT -> CONFIRMED|FAILED`` (ADR-0012 refined). Each external
HTTP call is followed by its own short transaction (ADR-0011) — no DB transaction
ever wraps an HTTP call. Idempotency is structural: `execute()` is safe to call
twice for the same intent because it first looks up any existing trade by
`intent_id` (UNIQUE) and resumes from its persisted state.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.execution import repo
from src.execution.enums import TradeEvent, TradeStatus
from src.execution.models import Trade
from src.execution.schemas import TradeDTO, TradeIntentDTO
from src.shared.clients.capital_com import (
    CapitalClient,
    CapitalRejectedError,
    CapitalTransportError,
    ConfirmsResponse,
)

logger = logging.getLogger(__name__)

# GET /confirms is polled with a short bounded backoff — 99% of market fills
# resolve to a terminal state well within this budget. A still-SENT trade after
# the budget is left for the slice #2 WebSocket reconcile.
_CONFIRMS_MAX_RETRIES = 3
_CONFIRMS_BACKOFF_S = 0.2

# Terminal FSM states — `execute()` returns these as-is (idempotent replay).
_TERMINAL: frozenset[TradeStatus] = frozenset(
    {TradeStatus.CONFIRMED, TradeStatus.FAILED}
)


class InvalidTransitionError(Exception):
    """Raised when `fsm_next` is asked for an undefined `(status, event)` pair."""


# (current status, event) -> next status. Any pair not in the table is invalid.
_FSM: dict[tuple[TradeStatus, TradeEvent], TradeStatus] = {
    (TradeStatus.PENDING, TradeEvent.ORDER_SENT): TradeStatus.SENT,
    (TradeStatus.PENDING, TradeEvent.REJECTED): TradeStatus.FAILED,
    (TradeStatus.PENDING, TradeEvent.ABANDONED): TradeStatus.FAILED,
    (TradeStatus.SENT, TradeEvent.CONFIRMED): TradeStatus.CONFIRMED,
    (TradeStatus.SENT, TradeEvent.REJECTED): TradeStatus.FAILED,
}


def fsm_next(status: TradeStatus, event: TradeEvent) -> TradeStatus:
    """Pure FSM transition. Raises `InvalidTransitionError` for undefined pairs."""
    try:
        return _FSM[(status, event)]
    except KeyError as exc:
        raise InvalidTransitionError(
            f"No transition from {status} on event {event}"
        ) from exc


class ExecutionServiceImpl:
    def __init__(self, *, session: AsyncSession, capital_client: CapitalClient) -> None:
        self._session = session
        self._capital = capital_client

    async def execute(self, intent: TradeIntentDTO) -> TradeDTO:
        """Open a market order for `intent`, driving the FSM to a terminal state.

        Safe to call twice for the same intent: an existing trade is resumed from
        its persisted state rather than re-sent.
        """
        existing = await repo.get_trade_by_intent(self._session, intent.id)
        if existing is not None:
            return await self._resume(existing)

        # TX1: persist the trade as PENDING before any external effect.
        trade = await repo.insert_trade(
            self._session, intent=intent, status=TradeStatus.PENDING
        )
        await self._session.commit()
        await self._session.refresh(trade)
        return await self._drive(trade, intent)

    async def has_active_trade_for_asset(self, asset: str) -> bool:
        return await repo.has_active_trade(self._session, asset)

    async def list_open_trades(self) -> list[TradeDTO]:
        rows = await repo.list_open_trades(self._session)
        return [repo.to_trade_dto(row) for row in rows]

    # ── internals ───────────────────────────────────────────────────────────

    async def _resume(self, trade: Trade) -> TradeDTO:
        """Re-entry path: a trade already exists for this intent."""
        status = TradeStatus(trade.status)
        if status in _TERMINAL:
            return repo.to_trade_dto(trade)
        if status is TradeStatus.PENDING:
            # A prior run crashed before the order was sent. We cannot tell whether
            # it reached the broker, so we fail it defensively rather than risk a
            # double-send. SENT-stuck rows are left for the slice #2 WS reconcile.
            logger.warning(
                "execution_recovered_stuck_pending trade_id=%d intent_id=%d",
                trade.id,
                trade.intent_id,
            )
            await self._transition(
                trade,
                TradeEvent.ABANDONED,
                failure_reason="recovered stuck PENDING — order may or may not have sent",
            )
        return repo.to_trade_dto(trade)

    async def _drive(self, trade: Trade, intent: TradeIntentDTO) -> TradeDTO:
        # `intent.asset` is the Capital.com epic chosen upstream from the
        # tradeable-epics whitelist; no enum resolution needed.
        epic = intent.asset

        # TX2: place the order, then transition based on the broker's response.
        try:
            order = await self._capital.place_order(
                epic=epic,
                direction=intent.direction,
                size=intent.size,
                stop_level=intent.stop_loss_price,
                limit_level=intent.take_profit_price,
            )
        except CapitalRejectedError as exc:
            await self._transition(
                trade, TradeEvent.REJECTED, failure_reason=f"broker rejected order: {exc}"
            )
            return repo.to_trade_dto(trade)
        except CapitalTransportError as exc:
            # No in-tick retry (out of scope): fail defensively instead.
            await self._transition(
                trade, TradeEvent.ABANDONED, failure_reason=f"transport failure: {exc}"
            )
            return repo.to_trade_dto(trade)

        await self._transition(
            trade, TradeEvent.ORDER_SENT, broker_deal_reference=order.deal_reference
        )

        # TX3: poll confirms and resolve to a terminal state (or leave SENT).
        confirms = await self._poll_confirms(order.deal_reference)
        if confirms is None:
            logger.warning(
                "execution_confirms_unavailable trade_id=%d deal_ref=%s -- left SENT",
                trade.id,
                order.deal_reference,
            )
            return repo.to_trade_dto(trade)

        if confirms.is_accepted:
            await self._transition(
                trade, TradeEvent.CONFIRMED, broker_order_id=confirms.deal_id
            )
        else:
            await self._transition(
                trade,
                TradeEvent.REJECTED,
                failure_reason=f"broker rejected fill: {confirms.reason or 'unknown'}",
            )
        return repo.to_trade_dto(trade)

    async def _poll_confirms(self, deal_reference: str) -> ConfirmsResponse | None:
        """GET /confirms with bounded backoff. None if still unavailable after retries."""
        for attempt in range(_CONFIRMS_MAX_RETRIES):
            try:
                return await self._capital.get_confirms(deal_reference)
            except CapitalTransportError:
                if attempt < _CONFIRMS_MAX_RETRIES - 1:
                    await asyncio.sleep(_CONFIRMS_BACKOFF_S)
        return None

    async def _transition(
        self,
        trade: Trade,
        event: TradeEvent,
        *,
        broker_deal_reference: str | None = None,
        broker_order_id: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        """Apply one FSM transition and commit it (one external effect, one TX)."""
        trade.status = fsm_next(TradeStatus(trade.status), event).value
        if broker_deal_reference is not None:
            trade.broker_deal_reference = broker_deal_reference
        if broker_order_id is not None:
            trade.broker_order_id = broker_order_id
        if failure_reason is not None:
            trade.failure_reason = failure_reason
        await self._session.commit()
        await self._session.refresh(trade)
        logger.info(
            "execution_transition trade_id=%d event=%s status=%s",
            trade.id,
            event,
            trade.status,
        )
