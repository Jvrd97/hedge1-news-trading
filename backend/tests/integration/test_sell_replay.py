# [review:need-review] integ-tests-llm
# summary: analysis service built through the Claude-only cm (CLI presence stubbed).
"""Integration: a SELL signal is executed as a short — TP below entry, SL above.

Boundary: testcontainers Postgres + respx-mocked Capital.com. Drives the real
orchestrator Phase 3 (`_run_phase3`) over a seeded SELL signal.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis.api import analysis_service_cm
from src.execution.enums import TradeStatus
from src.execution.models import Trade
from src.orchestrator.services import _run_phase3
from src.settings.repo import ConsiliumConfig, SeatConfig
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
PREFS_OFF = json.loads((CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text())
POSITIONS_BUY = json.loads((CASSETTES / "capital_com_positions_buy.json").read_text())
CONFIRMS_ACCEPTED = json.loads((CASSETTES / "capital_com_confirms_accepted.json").read_text())
BASE_URL = "https://demo-api-capital.backend-capital.com"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}

MARKET_US500 = {
    "instrument": {"epic": "US500", "name": "US 500", "currency": "USD"},
    "dealingRules": {
        "minStepDistance": {"unit": "POINTS", "value": 0.001},
        "minDealSize": {"unit": "POINTS", "value": 0.001},
        "minNormalStopOrLimitDistance": {"unit": "POINTS", "value": 0.5},
    },
    "snapshot": {"marketStatus": "TRADEABLE", "bid": 5440.0, "offer": 5441.0},
}
ACCOUNTS = {
    "accounts": [
        {
            "accountId": "12345678",
            "currency": "EUR",
            "balance": {
                "balance": 100000.0,
                "deposit": 100000.0,
                "profitLoss": 0.0,
                "available": 100000.0,
            },
            "preferred": True,
        }
    ]
}


def _settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_api_key="test-api-key",
        capital_com_identifier="user@example.com",
        capital_com_password=SecretStr("hunter2"),
        capital_com_base_url=BASE_URL,
    )


def _mock_capital() -> None:
    respx.post(f"{BASE_URL}/api/v1/session").mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(f"{BASE_URL}/api/v1/accounts/preferences").mock(
        return_value=httpx.Response(200, json=PREFS_OFF)
    )
    respx.get(f"{BASE_URL}/api/v1/markets/US500").mock(
        return_value=httpx.Response(200, json=MARKET_US500)
    )
    respx.get(f"{BASE_URL}/api/v1/accounts").mock(return_value=httpx.Response(200, json=ACCOUNTS))
    respx.post(f"{BASE_URL}/api/v1/positions").mock(
        return_value=httpx.Response(200, json=POSITIONS_BUY)
    )
    respx.get(f"{BASE_URL}/api/v1/confirms/o_buy_ref_123").mock(
        return_value=httpx.Response(200, json=CONFIRMS_ACCEPTED)
    )


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    statements = (
        "DELETE FROM trades",
        "DELETE FROM trade_intents",
        "DELETE FROM account_snapshots",
        "DELETE FROM signals",
        "DELETE FROM llm_calls",
        "DELETE FROM news",
    )
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))
        await conn.execute(
            text(
                "INSERT INTO capital_com_epics (epic, tradeable) VALUES ('US500', true)"
                " ON CONFLICT (epic) DO UPDATE SET tradeable = EXCLUDED.tradeable"
            )
        )
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


async def _seed_sell_signal(engine: AsyncEngine) -> int:  # type: ignore[type-arg]
    """A SELL signal with absolute prices: TP below entry, SL above entry."""
    async with engine.begin() as conn:
        news_id = (
            await conn.execute(
                text(
                    "INSERT INTO news"
                    " (uuid_from_elements, url_hash, url, title, snippet,"
                    " source, published_at, fetched_at)"
                    " VALUES (:h, :h, 'https://e.com/n', 't', '', 'reuters', now(), now())"
                    " RETURNING id"
                ),
                {"h": "s" * 64},
            )
        ).scalar_one()
        signal_id = (
            await conn.execute(
                text(
                    "INSERT INTO signals"
                    " (news_id, asset, direction, confidence, entry_offset_pct,"
                    "  take_profit_pct, stop_loss_pct, entry_price_estimate,"
                    "  take_profit_price, stop_loss_price, reasoning, clamped, created_at)"
                    " VALUES (:nid, 'US500', 'SELL', 0.75, 0.2, 1.5, 1.0,"
                    "  5441.0, 5400.0, 5500.0, 'bearish', false, now())"
                    " RETURNING id"
                ),
                {"nid": news_id},
            )
        ).scalar_one()
    return int(signal_id)


@respx.mock
async def test_sell_signal_opens_a_short_trade(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_capital()
    await _seed_sell_signal(test_engine)
    settings = _settings()
    # The cm refuses to start without the CLI on PATH; Phase 3 never calls it.
    monkeypatch.setattr("src.analysis.api.shutil.which", lambda _binary: "/usr/bin/claude")
    seat = SeatConfig("sonnet")

    async with (
        CapitalClient.create(settings) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        analysis_service_cm(
            async_sessionmaker(bind=test_engine, expire_on_commit=False, autoflush=False),
            filter_threshold=0.6,
            daily_budget_usd=Decimal("10.0"),
            claude_cli_binary="claude",
            consilium=ConsiliumConfig(coordinator=seat, analyst=seat, critic=seat, optimist=seat),
            veto_threshold=0.8,
            classifier_assets=("US500", "GOLD", "OIL_CRUDE"),
        ) as analysis_svc,
    ):
        await _run_phase3(session, capital, analysis_svc, settings)

    async with AsyncSession(test_engine) as session:
        trade = (await session.execute(select(Trade))).scalar_one()

    assert trade.direction == "SELL"
    assert trade.status == TradeStatus.CONFIRMED.value
    # The defining property of a short: TP below entry, SL above entry.
    assert trade.take_profit_price < trade.entry_price_estimate
    assert trade.stop_loss_price > trade.entry_price_estimate
