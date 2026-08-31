# [review:need-review] apikeys-01
# summary: the API key is a SecretStr on Settings now, so create() unwraps both
# halves of the broker credential in one place before building the client
"""CapitalClient — async context manager wrapping Capital.com REST.

Lifecycle:
    async with CapitalClient.create(settings) as client:
        account = await client.get_account()

`create()` performs login + reads preferences + refuses hedging accounts unless
`ALLOW_HEDGING_MODE=true`. Subsequent calls auto-renew the session on a single
401, then escalate to `CapitalAuthError`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from types import TracebackType
from typing import Self

import httpx

from src.shared.clients.capital_com.auth import (
    HEADER_CST,
    HEADER_SECURITY_TOKEN,
    establish_session,
)
from src.shared.clients.capital_com.errors import (
    CapitalAuthError,
    CapitalRejectedError,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.clients.capital_com.schemas import (
    Account,
    AccountPreferences,
    AccountPreferencesRaw,
    AccountsResponse,
    ActivityEntry,
    ActivityResponseRaw,
    ConfirmsResponse,
    ConfirmsResponseRaw,
    DealingRules,
    EpicRow,
    MarketDetails,
    MarketDetailsRaw,
    MarketSnapshotResponseRaw,
    OpenPosition,
    OpenPositionsResponseRaw,
    PlaceOrderResponse,
    PlaceOrderResponseRaw,
    PriceBarRaw,
    PricesResponseRaw,
)
from src.shared.config import Settings, reveal
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)

_PREFERENCES_PATH = "/api/v1/accounts/preferences"
_ACCOUNTS_PATH = "/api/v1/accounts"
_MARKETS_PATH = "/api/v1/markets"
_POSITIONS_PATH = "/api/v1/positions"
_CONFIRMS_PATH = "/api/v1/confirms"
_PRICES_PATH = "/api/v1/prices"
_MARKET_NAV_PATH = "/api/v1/marketnavigation"
_ACTIVITY_PATH = "/api/v1/history/activity"
# Capital.com nests instruments deep; hard cap prevents pathological loops.
_MAX_NAV_DEPTH = 12


def _format_capital_dt(dt: datetime) -> str:
    """Capital.com `/history/activity` expects naive ISO-8601 (no `Z`, no offset).
    We always send UTC. A naive input is treated as already-UTC."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


class CapitalClient:
    """Capital.com REST client. Use via `async with CapitalClient.create(settings) as c`."""

    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        api_key: str,
        identifier: str,
        password: str,
        allow_hedging_mode: bool,
        owns_http: bool,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._identifier = identifier
        self._password = password
        self._allow_hedging_mode = allow_hedging_mode
        self._owns_http = owns_http
        self._cst: str | None = None
        self._security_token: str | None = None
        # Market details (dealing rules) are static for the life of a session —
        # cache them per instance, lazily, and drop the cache on re-login.
        self._market_details_cache: dict[str, MarketDetails] = {}
        # Serializes the auth-refresh path: under concurrent GETs (analysis
        # synth wave 2 fans out 3+ get_quote calls) a simultaneous 401 on
        # multiple coroutines could trigger 3 parallel `_login()` calls and
        # leave (`_cst`, `_security_token`) inconsistent between the two
        # assignments. The lock serializes the refresh; the double-check on
        # `_cst` after acquiring the lock lets followers reuse the leader's
        # fresh token instead of re-logging in.
        self._login_lock = asyncio.Lock()

    # ── lifecycle ───────────────────────────────────────────────────────────

    @classmethod
    @asynccontextmanager
    async def create(
        cls,
        settings: Settings,
        *,
        http: httpx.AsyncClient | None = None,
    ) -> AsyncGenerator[Self]:
        """Build, login, verify preferences, yield. Closes owned http client on exit."""
        api_key = reveal(settings.capital_com_api_key)
        password = reveal(settings.capital_com_password)
        if not api_key or settings.capital_com_identifier is None or not password:
            raise CapitalAuthError(
                "Capital.com credentials not configured "
                "(CAPITAL_COM_API_KEY / IDENTIFIER / PASSWORD)."
            )

        owns_http = http is None
        if http is None:
            http = httpx.AsyncClient(base_url=settings.capital_com_base_url, timeout=10.0)

        client = cls(
            http=http,
            api_key=api_key,
            identifier=settings.capital_com_identifier,
            password=password,
            allow_hedging_mode=settings.allow_hedging_mode,
            owns_http=owns_http,
        )
        try:
            await client._login()
            await client._enforce_preferences()
            yield client
        finally:
            if owns_http:
                await http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._owns_http:
            await self._http.aclose()

    # ── public methods ──────────────────────────────────────────────────────

    async def get_account_preferences(self) -> AccountPreferences:
        response = await self._authed_get(_PREFERENCES_PATH)
        raw = AccountPreferencesRaw.model_validate(response.json())
        return AccountPreferences(hedging_mode=raw.hedging_mode)

    async def get_account(self) -> Account:
        """Return the preferred account flattened to a single Account DTO."""
        response = await self._authed_get(_ACCOUNTS_PATH)
        parsed = AccountsResponse.model_validate(response.json())
        if not parsed.accounts:
            raise CapitalTransportError("Capital.com /accounts returned empty list.")
        primary = next((a for a in parsed.accounts if a.preferred), parsed.accounts[0])
        return Account(
            account_id=primary.account_id,
            currency=primary.currency,
            balance=primary.balance.balance,
            available=primary.balance.available,
            profit_loss=primary.balance.profit_loss,
        )

    async def get_quote(self, epic: str) -> Quote:
        """Fetch the current bid/ask for one instrument. Never cached — prices move.

        Validates only the `snapshot` block: a price read must not fail when the
        broker returns incomplete `dealingRules` (it does so for some instruments).
        """
        raw = await self._fetch_market(epic)
        snapshot = MarketSnapshotResponseRaw.model_validate(raw).snapshot
        return Quote(
            bid=snapshot.bid,
            ask=snapshot.offer,
            fetched_at=datetime.now(UTC),
        )

    async def get_market_details(self, epic: str) -> MarketDetails:
        """Fetch dealing rules for one instrument, cached per instance after first use."""
        cached = self._market_details_cache.get(epic)
        if cached is not None:
            return cached
        raw = MarketDetailsRaw.model_validate(await self._fetch_market(epic))
        rules = raw.dealing_rules
        # The broker omits minNormalStopOrLimitDistance for some demo instruments.
        # Fall back to controlled-risk distance, then to the price step.
        min_stop = (
            rules.min_normal_stop_or_limit_distance
            or rules.min_controlled_risk_stop_distance
            or rules.min_step_distance
        )
        details = MarketDetails(
            epic=epic,
            dealing_rules=DealingRules(
                min_deal_size=rules.min_deal_size.value,
                min_stop_distance=min_stop.value,
                deal_size_step=rules.min_step_distance.value,
            ),
        )
        self._market_details_cache[epic] = details
        return details

    async def place_order(
        self,
        *,
        epic: str,
        direction: str,
        size: Decimal,
        stop_level: Decimal,
        limit_level: Decimal,
    ) -> PlaceOrderResponse:
        """POST a market order with absolute stop/profit levels. Returns the dealReference.

        Capital.com REST naming: `stopLevel` = stop-loss, `profitLevel` = take-profit
        (for OPEN positions). `limitLevel` is a working-order field for the entry
        price of a pending order, NOT take-profit — sending it on a market POST
        is silently ignored by the broker, which is why TP used to never appear.
        We keep the kwarg name `limit_level` for backwards compatibility with
        callers; on the wire it goes out as `profitLevel`.

        Raises `CapitalRejectedError` on a 4xx business rejection,
        `CapitalTransportError` on 5xx / network failure.
        """
        body: dict[str, object] = {
            "epic": epic,
            "direction": direction,
            "size": float(size),
            "stopLevel": float(stop_level),
            "profitLevel": float(limit_level),
            "guaranteedStop": False,
        }
        response = await self._authed_post(_POSITIONS_PATH, body)
        if response.status_code >= 400:
            raise CapitalRejectedError(
                f"Capital.com POST /positions HTTP {response.status_code}: {response.text}"
            )
        raw = PlaceOrderResponseRaw.model_validate(response.json())
        return PlaceOrderResponse(deal_reference=raw.deal_reference)

    async def get_confirms(self, deal_reference: str) -> ConfirmsResponse:
        """Read the terminal outcome of a placed order. Raises `CapitalTransportError`
        if the confirmation is not yet available (caller may retry)."""
        response = await self._authed_get(f"{_CONFIRMS_PATH}/{deal_reference}")
        raw = ConfirmsResponseRaw.model_validate(response.json())
        return ConfirmsResponse(
            deal_reference=raw.deal_reference,
            deal_id=raw.deal_id,
            deal_status=raw.deal_status,
            reason=raw.reason,
        )

    async def get_open_positions(self) -> list[OpenPosition]:
        """List broker-side open positions. Used by the reconciler to detect
        server-side closures (SL/TP/manual): any DB trade with a `broker_order_id`
        whose `dealId` is no longer in this list has been closed at the broker."""
        response = await self._authed_get(_POSITIONS_PATH)
        parsed = OpenPositionsResponseRaw.model_validate(response.json())
        return [
            OpenPosition(
                deal_id=item.position.deal_id,
                epic=item.market.epic,
                direction=item.position.direction,
                size=item.position.size,
            )
            for item in parsed.positions
        ]

    async def get_account_activity(
        self,
        *,
        from_dt: datetime,
        to_dt: datetime | None = None,
    ) -> list[ActivityEntry]:
        """Account activity history, newest first as returned by the broker.

        The reconciler scans this for `type=POSITION, status=CLOSED` entries to
        recover the close price and timestamp of a position that disappeared
        from `/positions`. `from_dt` is required (Capital.com rejects an
        unbounded request); pass the open-time of the oldest trade you need to
        reconcile, minus a small safety margin.
        """
        # `detailed=true` is required for `details.workingOrderId` and the
        # close `level`/`direction` we need to reconcile a close back into the DB.
        params = [("from", _format_capital_dt(from_dt)), ("detailed", "true")]
        if to_dt is not None:
            params.append(("to", _format_capital_dt(to_dt)))
        query = "&".join(f"{k}={v}" for k, v in params)
        response = await self._authed_get(f"{_ACTIVITY_PATH}?{query}")
        parsed = ActivityResponseRaw.model_validate(response.json())
        return [
            ActivityEntry(
                date_utc=row.date_utc,
                deal_id=row.deal_id,
                epic=row.epic,
                type=row.type,
                status=row.status,
                source=row.source,
                deal_reference=row.details.deal_reference if row.details else None,
                working_order_id=row.details.working_order_id if row.details else None,
                level=row.details.level if row.details else None,
                size=row.details.size if row.details else None,
                direction=row.details.direction if row.details else None,
            )
            for row in parsed.activities
        ]

    async def get_price_history(
        self,
        epic: str,
        *,
        resolution: str = "DAY",
        max_bars: int,
    ) -> list[PriceBarRaw]:
        """Fetch up to `max_bars` historical OHLC bars for one instrument.

        Returns the raw bid/ask bars unchanged — mid-price conversion is the
        consuming module's concern (`prices.adapters`). Single request, no
        pagination: the caller picks `max_bars` to cover the desired window.
        """
        path = f"{_PRICES_PATH}/{epic}?resolution={resolution}&max={max_bars}"
        response = await self._authed_get(path)
        return PricesResponseRaw.model_validate(response.json()).prices

    async def get_price_history_window(
        self,
        epic: str,
        *,
        resolution: str,
        from_dt: datetime,
        to_dt: datetime,
    ) -> list[PriceBarRaw]:
        """Fetch OHLC bars for one instrument within a `[from_dt, to_dt]` window.

        Distinct from `get_price_history` (which is bar-count-bounded): this
        variant uses the broker's `from`/`to` query parameters, which is what
        the chart-context endpoints need. Capital.com expects naive ISO-8601
        (no `Z`, no offset) for these params; we send UTC.
        """
        params = [
            ("resolution", resolution),
            ("from", _format_capital_dt(from_dt)),
            ("to", _format_capital_dt(to_dt)),
        ]
        query = "&".join(f"{k}={v}" for k, v in params)
        response = await self._authed_get(f"{_PRICES_PATH}/{epic}?{query}")
        return PricesResponseRaw.model_validate(response.json()).prices

    # ── internals ───────────────────────────────────────────────────────────

    async def get_all_epics(self) -> list[EpicRow]:
        """Walk the marketnavigation tree and return every leaf market.

        Returns `EpicRow`s deduplicated by epic. ``tradeable`` mirrors the
        broker's ``streamingPricesAvailable`` flag (capability of the
        instrument, independent of current session/marketStatus); ``name`` and
        ``asset_class`` carry ``instrumentName``/``instrumentType`` so prompts
        can show a human-readable instrument instead of a bare code.

        Traversal is depth-first with a depth cap (`_MAX_NAV_DEPTH`) and a
        visited-set on node IDs to guard against cycles in the broker's tree.
        """
        seen_nodes: set[str] = set()
        epics: dict[str, EpicRow] = {}

        async def walk(node_id: str | None, depth: int) -> None:
            if depth > _MAX_NAV_DEPTH:
                return
            path = _MARKET_NAV_PATH if node_id is None else f"{_MARKET_NAV_PATH}/{node_id}"
            response = await self._get_with_429_retry(path)
            payload = response.json()
            for market in payload.get("markets") or []:
                epic = market.get("epic")
                if not isinstance(epic, str):
                    continue
                name = market.get("instrumentName")
                asset_class = market.get("instrumentType")
                epics[epic] = EpicRow(
                    epic=epic,
                    tradeable=bool(market.get("streamingPricesAvailable", False)),
                    name=name if isinstance(name, str) and name else None,
                    asset_class=(
                        asset_class
                        if isinstance(asset_class, str) and asset_class
                        else None
                    ),
                )
            for child in payload.get("nodes") or []:
                child_id = child.get("id")
                if not isinstance(child_id, str) or child_id in seen_nodes:
                    continue
                seen_nodes.add(child_id)
                # Capital.com throttles ~10 req/s — cheap delay keeps the
                # marketnavigation walk under the limit without backoff.
                await asyncio.sleep(0.15)
                await walk(child_id, depth + 1)

        await walk(None, 0)
        return list(epics.values())

    async def _get_with_429_retry(
        self, path: str, *, max_retries: int = 3
    ) -> httpx.Response:
        """`_authed_get` with explicit 429 backoff for the marketnavigation walk.

        Capital.com surfaces 429 as `CapitalTransportError`; catch it and retry
        with exponential backoff so a single overshoot doesn't abort the whole
        tree walk.
        """
        delay = 1.0
        for attempt in range(max_retries):
            try:
                return await self._authed_get(path)
            except CapitalTransportError as exc:
                if "HTTP 429" not in str(exc) or attempt == max_retries - 1:
                    raise
                await asyncio.sleep(delay)
                delay *= 2
        # Unreachable — loop either returns or raises.
        raise CapitalTransportError(f"Capital.com {path} 429 retry exhausted")

    async def _fetch_market(self, epic: str) -> dict[str, object]:
        """Raw `/markets/{epic}` JSON. Callers validate only the slice they need —
        `get_quote` the snapshot, `get_market_details` the dealing rules."""
        response = await self._authed_get(f"{_MARKETS_PATH}/{epic}")
        data: dict[str, object] = response.json()
        return data

    async def _login(self) -> None:
        cst, token = await establish_session(
            self._http,
            api_key=self._api_key,
            identifier=self._identifier,
            password=self._password,
        )
        self._cst = cst
        self._security_token = token
        # A fresh session may see different dealing rules — invalidate the cache.
        self._market_details_cache.clear()

    async def _enforce_preferences(self) -> None:
        prefs = await self.get_account_preferences()
        if prefs.hedging_mode and not self._allow_hedging_mode:
            raise IncompatibleAccountConfig(
                "Capital.com account has hedgingMode=ON. Disable it in the Capital.com UI "
                "or set ALLOW_HEDGING_MODE=true."
            )

    async def _authed_get(self, path: str) -> httpx.Response:
        if self._cst is None or self._security_token is None:
            raise CapitalAuthError("CapitalClient used before successful login.")
        response = await self._send_get(path)
        if response.status_code != 401:
            return response
        await self._refresh_session_locked()
        response = await self._send_get(path)
        if response.status_code == 401:
            raise CapitalAuthError(f"Capital.com {path} returned 401 after re-login.")
        return response

    async def _send_get(self, path: str) -> httpx.Response:
        try:
            response = await self._http.get(
                path,
                headers={
                    HEADER_CST: self._cst or "",
                    HEADER_SECURITY_TOKEN: self._security_token or "",
                },
            )
        except httpx.RequestError as exc:
            raise CapitalTransportError(f"Capital.com {path} network error: {exc}") from exc
        if response.status_code >= 500:
            raise CapitalTransportError(
                f"Capital.com {path} HTTP {response.status_code}: {response.text}"
            )
        if response.status_code >= 400 and response.status_code != 401:
            raise CapitalTransportError(
                f"Capital.com {path} HTTP {response.status_code}: {response.text}"
            )
        return response

    async def _refresh_session_locked(self) -> None:
        """Serialize concurrent re-logins. After acquiring the lock, the
        token snapshot taken before waiting is compared against the live
        token — if a peer already refreshed, this coroutine skips the login.
        """
        token_before = self._security_token
        async with self._login_lock:
            if self._security_token is not None and self._security_token != token_before:
                # Peer refreshed the session while we waited — reuse its token.
                return
            logger.info("capital_com_session_expired -- attempting re-login")
            await self._login()

    async def _authed_post(self, path: str, json_body: dict[str, object]) -> httpx.Response:
        """POST with one transparent re-login on 401. 4xx responses are returned
        as-is so the caller can map them to `CapitalRejectedError`."""
        if self._cst is None or self._security_token is None:
            raise CapitalAuthError("CapitalClient used before successful login.")
        response = await self._send_post(path, json_body)
        if response.status_code != 401:
            return response
        await self._refresh_session_locked()
        response = await self._send_post(path, json_body)
        if response.status_code == 401:
            raise CapitalAuthError(f"Capital.com {path} returned 401 after re-login.")
        return response

    async def _send_post(self, path: str, json_body: dict[str, object]) -> httpx.Response:
        try:
            response = await self._http.post(
                path,
                json=json_body,
                headers={
                    HEADER_CST: self._cst or "",
                    HEADER_SECURITY_TOKEN: self._security_token or "",
                },
            )
        except httpx.RequestError as exc:
            raise CapitalTransportError(f"Capital.com {path} network error: {exc}") from exc
        if response.status_code >= 500:
            raise CapitalTransportError(
                f"Capital.com {path} HTTP {response.status_code}: {response.text}"
            )
        return response
