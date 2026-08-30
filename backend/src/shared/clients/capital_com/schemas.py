# [review:need-review] run11-01-epic-instrument-names
# summary: EpicRow carries epic, tradeable and broker name/asset_class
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


# ── Open positions (GET /api/v1/positions) ──────────────────────────────────


class _OpenPositionPositionBlockRaw(_CapitalModel):
    deal_id: str = Field(alias="dealId")
    direction: str
    size: Decimal
    level: Decimal | None = None  # open level — present on real positions


class _OpenPositionMarketBlockRaw(_CapitalModel):
    epic: str


class _OpenPositionRaw(_CapitalModel):
    position: _OpenPositionPositionBlockRaw
    market: _OpenPositionMarketBlockRaw


class OpenPositionsResponseRaw(_CapitalModel):
    positions: list[_OpenPositionRaw]


@dataclass(frozen=True)
class OpenPosition:
    """Flattened broker open-position view — what `reconcile_open_trades` cares about."""

    deal_id: str
    epic: str
    direction: str
    size: Decimal


# ── Account activity (GET /api/v1/history/activity) ─────────────────────────


class _ActivityDetailsRaw(_CapitalModel):
    """The `details` block returned when `/history/activity?detailed=true` is
    requested. Only the fields the reconciler uses are declared (rest ignored).

    `working_order_id` is the bridge from our stored `broker_order_id` (which
    is the *working order's* dealId returned by `/confirms`) to the *position's*
    dealId carried at the top level of an activity row.
    """

    deal_reference: str | None = Field(default=None, alias="dealReference")
    working_order_id: str | None = Field(default=None, alias="workingOrderId")
    level: Decimal | None = None
    size: Decimal | None = None
    direction: str | None = None


class ActivityEntryRaw(_CapitalModel):
    """One row in `/history/activity?detailed=true`.

    A position OPEN is `type=POSITION, status=ACCEPTED, source=USER`; a CLOSE
    is `type=POSITION, status=ACCEPTED, source in {SL,TP,USER}` with a later
    timestamp and the opposite `details.direction`. Capital.com does NOT emit
    `status=CLOSED` — closes are also `ACCEPTED`. `dealId` is the position
    id and is the SAME for open and subsequent close.
    """

    date_utc: datetime = Field(alias="dateUTC")
    epic: str | None = None
    deal_id: str | None = Field(default=None, alias="dealId")
    type: str | None = None
    status: str | None = None
    source: str | None = None
    details: _ActivityDetailsRaw | None = None


class ActivityResponseRaw(_CapitalModel):
    activities: list[ActivityEntryRaw]


@dataclass(frozen=True)
class ActivityEntry:
    """Flattened activity entry. `details.*` fields are surfaced inline when
    the caller passed `detailed=true`; absent rows have these as None."""

    date_utc: datetime
    deal_id: str | None
    epic: str | None
    type: str | None
    status: str | None
    source: str | None
    deal_reference: str | None
    working_order_id: str | None
    level: Decimal | None
    size: Decimal | None
    direction: str | None


@dataclass(frozen=True)
class EpicRow:
    """One leaf market from the marketnavigation walk.

    `name`/`asset_class` mirror the broker's `instrumentName`/`instrumentType`.
    Both are optional: the walk keeps an epic even when the broker omits the
    metadata, and older rows in the table predate these columns.
    """

    epic: str
    tradeable: bool
    name: str | None = None
    asset_class: str | None = None
