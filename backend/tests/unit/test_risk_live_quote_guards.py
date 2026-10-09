# [review:need-review] security-hardening
# summary: unit — SL/TP side and distance are checked against the live fill
# price, and a stop further than MAX_SL_DISTANCE_PCT from it is refused.
"""Unit: risk guardrails measured from the live quote, not the LLM's estimate.

The entry price on a signal is the model's guess. An order fills at the ask
(BUY) or the bid (SELL), so a stop that looks below "entry" can already be
above the price the position actually opens at — an instant stop-out.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from src.analysis.api import Direction, SignalDTO
from src.risk import services as risk_services
from src.risk.services import (
    MAX_SL_DISTANCE_PCT,
    RiskServiceImpl,
    _live_fill_price,
    _within_max_stop_distance,
)
from src.shared.clients.capital_com import DealingRules, MarketDetails
from src.shared.dto.quote import Quote

EPIC = "US500"


def _quote(bid: str, ask: str) -> Quote:
    return Quote(bid=Decimal(bid), ask=Decimal(ask), fetched_at=datetime.now(UTC))


def test_buy_fills_at_ask_and_sell_at_bid() -> None:
    quote = _quote("99", "101")
    assert _live_fill_price(Direction.BUY, quote) == Decimal("101")
    assert _live_fill_price(Direction.SELL, quote) == Decimal("99")


def test_stop_within_cap_is_accepted() -> None:
    assert _within_max_stop_distance(Decimal("100"), Decimal("95"), MAX_SL_DISTANCE_PCT)


def test_stop_exactly_at_cap_is_accepted() -> None:
    reference = Decimal("100")
    stop = reference * (1 - MAX_SL_DISTANCE_PCT)
    assert _within_max_stop_distance(reference, stop, MAX_SL_DISTANCE_PCT)


def test_stop_beyond_cap_is_rejected() -> None:
    assert not _within_max_stop_distance(Decimal("100"), Decimal("80"), MAX_SL_DISTANCE_PCT)


def test_non_positive_reference_is_rejected() -> None:
    assert not _within_max_stop_distance(Decimal("0"), Decimal("1"), MAX_SL_DISTANCE_PCT)


# ── evaluate_and_persist, collaborators faked ────────────────────────────────


class _Portfolio:
    async def snapshot_account(self) -> Any:
        return SimpleNamespace(equity=Decimal("100000"))


class _Execution:
    async def has_active_trade_for_asset(self, asset: str) -> bool:
        return False


class _Capital:
    def __init__(self, bid: str, ask: str) -> None:
        self._quote = _quote(bid, ask)

    async def get_quote(self, epic: str) -> Quote:
        return self._quote

    async def get_market_details(self, epic: str) -> MarketDetails:
        rules = DealingRules(
            min_deal_size=Decimal("0.001"),
            min_stop_distance=Decimal("0.5"),
            deal_size_step=Decimal("0.001"),
        )
        return MarketDetails(epic=epic, dealing_rules=rules)


def _signal(direction: Direction, entry: str, take_profit: str, stop_loss: str) -> SignalDTO:
    return SignalDTO(
        id=1,
        news_id=1,
        asset=EPIC,
        direction=direction,
        confidence=Decimal("0.75"),
        entry_offset_pct=Decimal("0"),
        take_profit_pct=Decimal("1"),
        stop_loss_pct=Decimal("1"),
        entry_price_estimate=Decimal(entry),
        take_profit_price=Decimal(take_profit),
        stop_loss_price=Decimal(stop_loss),
        reasoning="r",
        clamped=False,
        quote_fetched_at=None,
        processed_at=None,
        created_at=datetime.now(UTC),
    )


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Stub the DB edges; collect what would have been persisted."""
    calls: list[dict[str, Any]] = []

    async def _tradeable(_session: object) -> list[Any]:
        return [SimpleNamespace(epic=EPIC)]

    async def _leverage(_session: object, _epic: str) -> int | None:
        return None

    async def _create(_session: object, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace(id=1, **kwargs)

    monkeypatch.setattr(risk_services, "get_tradeable_epics", _tradeable)
    monkeypatch.setattr(risk_services, "get_leverage_for_epic", _leverage)
    monkeypatch.setattr(risk_services, "create_trade_intent", _create)
    return calls


def _risk(bid: str, ask: str) -> RiskServiceImpl:
    return RiskServiceImpl(
        session=None,  # type: ignore[arg-type]
        portfolio=_Portfolio(),  # type: ignore[arg-type]
        execution=_Execution(),  # type: ignore[arg-type]
        capital_client=_Capital(bid, ask),  # type: ignore[arg-type]
        max_position_pct=Decimal("0.10"),
    )


async def test_happy_path_still_creates_an_intent(created: list[dict[str, Any]]) -> None:
    intent = await _risk("5440", "5441").evaluate_and_persist(
        _signal(Direction.BUY, "5441", "5500", "5400")
    )
    assert intent is not None
    assert len(created) == 1


async def test_buy_stop_above_live_ask_is_rejected(created: list[dict[str, Any]]) -> None:
    # Correct relative to the LLM's entry (5441), but the market has fallen to
    # 5390/5391: the stop at 5400 sits above the fill price.
    intent = await _risk("5390", "5391").evaluate_and_persist(
        _signal(Direction.BUY, "5441", "5500", "5400")
    )
    assert intent is None
    assert created == []


async def test_sell_stop_below_live_bid_is_rejected(created: list[dict[str, Any]]) -> None:
    intent = await _risk("5500", "5501").evaluate_and_persist(
        _signal(Direction.SELL, "5440", "5380", "5480")
    )
    assert intent is None
    assert created == []


async def test_stop_too_close_to_live_price_is_rejected(created: list[dict[str, Any]]) -> None:
    # 0.3 below the live ask, under the broker's 0.5 minimum.
    intent = await _risk("5440", "5441").evaluate_and_persist(
        _signal(Direction.BUY, "5420", "5500", "5440.7")
    )
    assert intent is None


async def test_far_stop_is_rejected(created: list[dict[str, Any]]) -> None:
    # 20% below the fill price — far beyond MAX_SL_DISTANCE_PCT.
    intent = await _risk("5440", "5441").evaluate_and_persist(
        _signal(Direction.BUY, "5441", "5500", "4350")
    )
    assert intent is None
    assert created == []
