"""Unit tests: trade FSM transition matrix (zero I/O)."""

from __future__ import annotations

import pytest
from src.execution.enums import TradeEvent, TradeStatus
from src.execution.executor import InvalidTransitionError, fsm_next


def test_pending_order_sent_goes_to_sent() -> None:
    assert fsm_next(TradeStatus.PENDING, TradeEvent.ORDER_SENT) is TradeStatus.SENT


def test_pending_rejected_goes_to_failed() -> None:
    assert fsm_next(TradeStatus.PENDING, TradeEvent.REJECTED) is TradeStatus.FAILED


def test_pending_abandoned_goes_to_failed() -> None:
    assert fsm_next(TradeStatus.PENDING, TradeEvent.ABANDONED) is TradeStatus.FAILED


def test_sent_confirmed_goes_to_confirmed() -> None:
    assert fsm_next(TradeStatus.SENT, TradeEvent.CONFIRMED) is TradeStatus.CONFIRMED


def test_sent_rejected_goes_to_failed() -> None:
    assert fsm_next(TradeStatus.SENT, TradeEvent.REJECTED) is TradeStatus.FAILED


@pytest.mark.parametrize(
    ("status", "event"),
    [
        (TradeStatus.PENDING, TradeEvent.CONFIRMED),  # can't confirm before sending
        (TradeStatus.SENT, TradeEvent.ORDER_SENT),  # can't re-send
        (TradeStatus.SENT, TradeEvent.ABANDONED),  # SENT is left for WS reconcile
    ],
)
def test_undefined_transitions_raise(
    status: TradeStatus, event: TradeEvent
) -> None:
    with pytest.raises(InvalidTransitionError):
        fsm_next(status, event)


def test_terminal_states_have_no_outgoing_transitions() -> None:
    for terminal in (TradeStatus.CONFIRMED, TradeStatus.FAILED):
        for event in TradeEvent:
            with pytest.raises(InvalidTransitionError):
                fsm_next(terminal, event)
