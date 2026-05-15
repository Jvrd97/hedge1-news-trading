"""Integration: ExecutionService.execute is idempotent.

Boundary: testcontainers Postgres + respx-mocked Capital.com. Calling execute()
twice for the same intent sends exactly one POST /positions and both calls return
the same CONFIRMED trade row.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest_asyncio
import respx
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.execution.api import create_trade_intent
from src.execution.enums import TradeStatus
from src.execution.executor import ExecutionServiceImpl
from src.execution.models import Trade
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads(
    (CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text()
)
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
POSITIONS_BUY = json.loads((CASSETTES / "capital_com_positions_buy.json").read_text())
CONFIRMS_ACCEPTED = json.loads(
    (CASSETTES / "capital_com_confirms_accepted.json").read_text()
)

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
POSITIONS_URL = f"{BASE_URL}/api/v1/positions"
CONFIRMS_URL = f"{BASE_URL}/api/v1/confirms/o_buy_ref_123"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}


def _settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_api_key="test-api-key",
        capital_com_identifier="user@example.com",
        capital_com_password=SecretStr("hunter2"),
        capital_com_base_url=BASE_URL,
    )


def _mock_capital_base() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))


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
        "DELETE FROM signals",
        "DELETE FROM news",
    )
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


async def _seed_signal(engine: AsyncEngine, *, url_hash: str = "e" * 64) -> int:  # type: ignore[type-arg]
    """Insert a news + signal chain and return the signal id (FK target for intents)."""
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
                {"h": url_hash},
            )
        ).scalar_one()
        signal_id = (
            await conn.execute(
                text(
                    "INSERT INTO signals"
                    " (news_id, asset, direction, confidence, entry_offset_pct,"
                    "  take_profit_pct, stop_loss_pct, reasoning, clamped, created_at)"
                    " VALUES (:nid, 'SPY', 'BUY', 0.8, 0.2, 1.5, 1.0, 'r', false, now())"
                    " RETURNING id"
                ),
                {"nid": news_id},
            )
        ).scalar_one()
    return int(signal_id)


@respx.mock
async def test_execute_twice_sends_one_order_and_returns_same_trade(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    _mock_capital_base()
    positions = respx.post(POSITIONS_URL).mock(
        return_value=httpx.Response(200, json=POSITIONS_BUY)
    )
    respx.get(CONFIRMS_URL).mock(
        return_value=httpx.Response(200, json=CONFIRMS_ACCEPTED)
    )

    signal_id = await _seed_signal(test_engine)
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        intent = await create_trade_intent(
            session,
            signal_id=signal_id,
            asset="SPY",
            direction="BUY",
            size=Decimal("1.0"),
            take_profit_price=Decimal("5500.0"),
            stop_loss_price=Decimal("5400.0"),
            entry_price_estimate=Decimal("5441.0"),
        )

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
    ):
        svc = ExecutionServiceImpl(session=session, capital_client=capital)
        first = await svc.execute(intent)
        second = await svc.execute(intent)

    assert first.status is TradeStatus.CONFIRMED
    assert second.status is TradeStatus.CONFIRMED
    assert first.id == second.id
    assert first.broker_order_id == "00DEAL123"
    # The second execute() resumed the existing CONFIRMED trade — no re-send.
    assert positions.call_count == 1

    async with AsyncSession(test_engine) as session:
        trades = list((await session.execute(select(Trade))).scalars())
    assert len(trades) == 1
