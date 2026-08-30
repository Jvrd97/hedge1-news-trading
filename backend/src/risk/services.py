"""RiskServiceImpl — gate, size, and persist a TradeIntent from a signal.

The arithmetic lives in pure top-level helpers (`_compute_size`,
`_tp_sl_on_correct_side`, `_meets_min_distance`) so it is unit-testable without
mocking the three collaborating services.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import Direction, SignalDTO
from src.execution.api import (
    ExecutionService,
    TradeIntentDTO,
    create_trade_intent,
)
from src.portfolio.api import PortfolioService
from src.shared.clients.capital_com import CapitalClient, DealingRules
from src.shared.clients.capital_com.repo import (
    get_leverage_for_epic,
    get_tradeable_epics,
)
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)

# Mirrors Settings.max_spread_pct; kept as a module constant so a directly
# constructed RiskService (tests, scripts) still refuses an untradeable spread.
_DEFAULT_MAX_SPREAD_PCT = Decimal("0.02")

# Default leverage applied when an epic row has no per-instrument override
# in `capital_com_epics.leverage`. Tuned for the €1000 demo balance so that
# notional x confidence clears the broker's `min_deal_size` for indices/OIL.
# Per-epic overrides are set via the Epics admin UI (PATCH /api/epics/<epic>).
_DEFAULT_LEVERAGE: Decimal = Decimal("20")



@dataclass(frozen=True)
class RiskInputs:
    """Everything risk needs from other modules to size and validate one signal."""

    equity: Decimal
    quote: Quote
    dealing_rules: DealingRules


def _tp_sl_on_correct_side(
    direction: Direction,
    entry: Decimal,
    take_profit: Decimal,
    stop_loss: Decimal,
) -> bool:
    """True if TP is on the profitable side and SL on the loss side for `direction`.

    BUY: TP above entry, SL below. SELL: the mirror. NONE is always rejected.
    """
    if direction is Direction.BUY:
        return take_profit > entry and stop_loss < entry
    if direction is Direction.SELL:
        return take_profit < entry and stop_loss > entry
    return False


def _meets_min_distance(
    entry: Decimal,
    take_profit: Decimal,
    stop_loss: Decimal,
    min_distance: Decimal,
) -> bool:
    """True if both TP and SL are at least `min_distance` away from entry."""
    return (
        abs(take_profit - entry) >= min_distance
        and abs(stop_loss - entry) >= min_distance
    )


async def _resolve_leverage(session: AsyncSession, epic_name: str) -> Decimal:
    """Per-epic leverage from `capital_com_epics.leverage`, or the default.

    Async only because the lookup is a SQL read — kept out of `_compute_size`
    so the sizing maths stays a pure, easily unit-testable helper.
    """
    stored = await get_leverage_for_epic(session, epic_name)
    return Decimal(str(stored)) if stored is not None else _DEFAULT_LEVERAGE


def _compute_size(
    *,
    equity: Decimal,
    max_position_pct: Decimal,
    confidence: Decimal,
    mid_price: Decimal,
    deal_size_step: Decimal,
    leverage: Decimal,
) -> Decimal:
    """Position size in instrument units, rounded DOWN to the broker's deal step.

    ``max_position_pct`` is a fraction of equity (e.g. ``0.02`` = 2%), so
    ``notional = equity * max_position_pct * confidence * leverage`` and
    ``size = notional / mid_price``. Returns ``Decimal("0")`` for a non-positive
    price or step (caller then rejects).
    """
    if mid_price <= 0 or deal_size_step <= 0:
        return Decimal("0")
    notional = equity * max_position_pct * confidence * leverage
    raw_size = notional / mid_price
    steps = (raw_size / deal_size_step).to_integral_value(rounding=ROUND_DOWN)
    return steps * deal_size_step


class RiskServiceImpl:
    def __init__(
        self,
        *,
        session: AsyncSession,
        portfolio: PortfolioService,
        execution: ExecutionService,
        capital_client: CapitalClient,
        max_position_pct: Decimal,
        # Defaulted so the existing constructors (and their tests) keep
        # working; the orchestrator passes the configured value.
        max_spread_pct: Decimal = _DEFAULT_MAX_SPREAD_PCT,
    ) -> None:
        self._session = session
        self._portfolio = portfolio
        self._execution = execution
        self._capital = capital_client
        self._max_position_pct = max_position_pct
        self._max_spread_pct = max_spread_pct

    async def evaluate_and_persist(  # noqa: PLR0911 — linear guard-clause chain; collapsing hurts readability
        self, signal: SignalDTO
    ) -> TradeIntentDTO | None:
        """Gate, size, and persist a TradeIntent for `signal`. None if rejected.

        Each rejection path logs a WARNING (except the benign NONE / active-trade
        cases) so the dashboard logs explain why a signal produced no trade.
        """
        if signal.direction is Direction.NONE:
            return None

        # `signal.asset` is the Capital.com epic the LLM picked from the
        # tradeable-epics whitelist (see analysis/adapters/openai.py system
        # prompt). Validate it against the DB — the LLM can still hallucinate.
        epic = signal.asset
        tradeable_rows = await get_tradeable_epics(self._session)
        tradeable = {row.epic for row in tradeable_rows}
        if epic not in tradeable:
            logger.warning(
                "risk_skip_untradeable_epic signal_id=%d epic=%s", signal.id, epic
            )
            return None

        if await self._execution.has_active_trade_for_asset(epic):
            logger.info(
                "risk_skip_active_trade epic=%s signal_id=%d", epic, signal.id
            )
            return None

        entry = signal.entry_price_estimate
        take_profit = signal.take_profit_price
        stop_loss = signal.stop_loss_price
        if entry is None or take_profit is None or stop_loss is None:
            logger.warning("risk_skip_missing_prices signal_id=%d", signal.id)
            return None

        inputs = await self._gather_inputs(epic)

        if not _tp_sl_on_correct_side(signal.direction, entry, take_profit, stop_loss):
            logger.warning(
                "risk_skip_tp_sl_wrong_side signal_id=%d direction=%s",
                signal.id,
                signal.direction,
            )
            return None

        if not _meets_min_distance(
            entry, take_profit, stop_loss, inputs.dealing_rules.min_stop_distance
        ):
            logger.warning("risk_skip_min_distance signal_id=%d", signal.id)
            return None

        # The broker's min-distance rule does not price the spread: a target
        # inside the bid/ask loses money even on a correct call. Both checks
        # below are arithmetic, not judgement — no verdict can overrule them.
        spread = inputs.quote.spread_pct()
        if spread > self._max_spread_pct:
            logger.warning(
                "risk_skip_wide_spread signal_id=%d epic=%s spread_pct=%s max=%s",
                signal.id,
                epic,
                spread,
                self._max_spread_pct,
            )
            return None
        if abs(take_profit - entry) <= (inputs.quote.ask - inputs.quote.bid):
            logger.warning(
                "risk_skip_target_inside_spread signal_id=%d target=%s spread=%s",
                signal.id,
                abs(take_profit - entry),
                inputs.quote.ask - inputs.quote.bid,
            )
            return None

        leverage = await _resolve_leverage(self._session, epic)
        size = _compute_size(
            equity=inputs.equity,
            max_position_pct=self._max_position_pct,
            confidence=signal.confidence,
            mid_price=inputs.quote.mid(),
            deal_size_step=inputs.dealing_rules.deal_size_step,
            leverage=leverage,
        )
        if size < inputs.dealing_rules.min_deal_size:
            logger.warning(
                "risk_skip_size_below_min signal_id=%d size=%s min=%s",
                signal.id,
                size,
                inputs.dealing_rules.min_deal_size,
            )
            return None

        intent = await create_trade_intent(
            self._session,
            signal_id=signal.id,
            asset=epic,
            direction=signal.direction.value,
            size=size,
            take_profit_price=take_profit,
            stop_loss_price=stop_loss,
            entry_price_estimate=entry,
        )
        logger.info(
            "risk_intent_created signal_id=%d intent_id=%d size=%s",
            signal.id,
            intent.id,
            size,
        )
        return intent

    async def _gather_inputs(self, epic: str) -> RiskInputs:
        """Collect equity, a fresh quote, and dealing rules for one epic."""
        snapshot = await self._portfolio.snapshot_account()
        quote = await self._capital.get_quote(epic)
        market = await self._capital.get_market_details(epic)
        return RiskInputs(
            equity=snapshot.equity,
            quote=quote,
            dealing_rules=market.dealing_rules,
        )
