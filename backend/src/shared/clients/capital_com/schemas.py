"""Internal Pydantic v2 schemas for parsing Capital.com REST responses.

These are NOT public API DTOs — they live behind `CapitalClient` and feed
business modules (`portfolio`, future `execution`) via frozen dataclasses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class _CapitalModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class AccountBalance(_CapitalModel):
    """`balance` block inside one account."""

    balance: Decimal
    deposit: Decimal
    profit_loss: Decimal = Field(alias="profitLoss")
    available: Decimal


class AccountRaw(_CapitalModel):
    account_id: str = Field(alias="accountId")
    account_name: str | None = Field(default=None, alias="accountName")
    currency: str
    balance: AccountBalance
    preferred: bool = False


class AccountsResponse(_CapitalModel):
    accounts: list[AccountRaw]


class AccountPreferencesRaw(_CapitalModel):
    """Capital.com returns `hedgingMode` as a boolean (true=hedging on)."""

    hedging_mode: bool = Field(alias="hedgingMode")


# ── Public structured outputs of CapitalClient methods ──────────────────────


class Account(_CapitalModel):
    """Flattened account snapshot returned by `CapitalClient.get_account()`."""

    account_id: str
    currency: str
    balance: Decimal
    available: Decimal
    profit_loss: Decimal


class AccountPreferences(_CapitalModel):
    hedging_mode: bool


# ── Market details (GET /api/v1/markets/{epic}) ─────────────────────────────


class _DealingRuleValue(_CapitalModel):
    """Capital.com wraps every dealing-rule number as `{unit, value}`."""

    value: Decimal


class DealingRulesRaw(_CapitalModel):
    min_step_distance: _DealingRuleValue = Field(alias="minStepDistance")
    min_deal_size: _DealingRuleValue = Field(alias="minDealSize")
    # The broker omits these for some instruments on demo (e.g. GOLD, OIL_CRUDE).
    # `get_market_details` falls back: normal -> controlled-risk -> step distance.
    min_normal_stop_or_limit_distance: _DealingRuleValue | None = Field(
        default=None, alias="minNormalStopOrLimitDistance"
    )
    min_controlled_risk_stop_distance: _DealingRuleValue | None = Field(
        default=None, alias="minControlledRiskStopDistance"
    )


class MarketSnapshotRaw(_CapitalModel):
    """Live price block. Capital names the ask `offer`."""

    bid: Decimal
    offer: Decimal


class MarketDetailsRaw(_CapitalModel):
    dealing_rules: DealingRulesRaw = Field(alias="dealingRules")
    snapshot: MarketSnapshotRaw


class MarketSnapshotResponseRaw(_CapitalModel):
    """`/markets/{epic}` narrowed to the live price block — used by `get_quote`,
    which must not depend on dealing-rules completeness (the broker omits
    `minNormalStopOrLimitDistance` for some instruments, e.g. US500 on demo)."""

    snapshot: MarketSnapshotRaw


@dataclass(frozen=True)
class DealingRules:
    """Broker constraints on order size and stop/limit distances for one instrument."""

    min_deal_size: Decimal
    min_stop_distance: Decimal
    deal_size_step: Decimal


@dataclass(frozen=True)
class MarketDetails:
    """Structured output of `CapitalClient.get_market_details()` — cached per instance."""

    epic: str
    dealing_rules: DealingRules


# ── Orders (POST /api/v1/positions, GET /api/v1/confirms/{ref}) ──────────────


class PlaceOrderResponseRaw(_CapitalModel):
    """POST /positions returns only a `dealReference`; the fill is read via confirms."""

    deal_reference: str = Field(alias="dealReference")


class ConfirmsResponseRaw(_CapitalModel):
    deal_reference: str = Field(alias="dealReference")
    deal_id: str | None = Field(default=None, alias="dealId")
    deal_status: str = Field(alias="dealStatus")
    reason: str | None = None


@dataclass(frozen=True)
class PlaceOrderResponse:
    """Structured output of `CapitalClient.place_order()`."""

    deal_reference: str


@dataclass(frozen=True)
class ConfirmsResponse:
    """Structured output of `CapitalClient.get_confirms()`.

    `deal_status` is "ACCEPTED" or "REJECTED"; `deal_id` is the broker order id
    (present on ACCEPTED); `reason` carries the rejection reason on REJECTED.
    """

    deal_reference: str
    deal_id: str | None
    deal_status: str
    reason: str | None

    @property
    def is_accepted(self) -> bool:
        return self.deal_status == "ACCEPTED"


# ── Historical prices (GET /api/v1/prices/{epic}) ────────────────────────────


class _OhlcPair(_CapitalModel):
    """Capital.com reports every OHLC point as a separate `{bid, ask}` pair."""

    bid: Decimal
    ask: Decimal


class PriceBarRaw(_CapitalModel):
    """One historical OHLC bar. `snapshotTimeUTC` is the bar's UTC timestamp;
    `lastTradedVolume` is omitted by the broker for some instruments."""

    snapshot_time_utc: datetime = Field(alias="snapshotTimeUTC")
    open_price: _OhlcPair = Field(alias="openPrice")
    high_price: _OhlcPair = Field(alias="highPrice")
    low_price: _OhlcPair = Field(alias="lowPrice")
    close_price: _OhlcPair = Field(alias="closePrice")
    last_traded_volume: Decimal | None = Field(default=None, alias="lastTradedVolume")


class PricesResponseRaw(_CapitalModel):
    """`/prices/{epic}` narrowed to the bar list — used by `get_price_history`."""

    prices: list[PriceBarRaw]
