"""Integration: run_hourly_chain end-to-end — Phase 1 + 2 + 3.

Boundary: testcontainers Postgres + respx for GDELT, Ollama, OpenAI, and the full
Capital.com surface (session / preferences / market / accounts / positions /
confirms). A real Capital.com endpoint is never called.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import LLMCall, Signal
from src.execution.models import Trade, TradeIntent
from src.news.models import News
from src.orchestrator.services import run_hourly_chain
from src.portfolio.models import AccountSnapshot
from src.shared.config import get_settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
GDELT_CASSETTE = json.loads((CASSETTES / "gdelt_spy_response.json").read_text())
QWEN_RELEVANT = json.loads((CASSETTES / "ollama_qwen_relevant.json").read_text())
OPENAI_BUY = json.loads((CASSETTES / "analysis_openai_us500_buy.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
PREFS_OFF = json.loads(
    (CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text()
)
POSITIONS_BUY = json.loads((CASSETTES / "capital_com_positions_buy.json").read_text())
CONFIRMS_ACCEPTED = json.loads(
    (CASSETTES / "capital_com_confirms_accepted.json").read_text()
)
ARTICLE_COUNT = len(GDELT_CASSETTE["articles"])

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
OLLAMA_URL = "http://localhost:11434/api/generate"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
BASE_URL = "https://demo-api-capital.backend-capital.com"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}

# A market with a fine deal-size step + a funded account, so a €-scale signal
# produces a non-zero position size.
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
            "accountName": "Demo",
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
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


def _mock_all_externals() -> None:
    respx.get(GDELT_URL).mock(return_value=httpx.Response(200, json=GDELT_CASSETTE))
    respx.post(OLLAMA_URL).mock(return_value=httpx.Response(200, json=QWEN_RELEVANT))
    respx.post(OPENAI_URL).mock(return_value=httpx.Response(200, json=OPENAI_BUY))
    respx.post(f"{BASE_URL}/api/v1/session").mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(f"{BASE_URL}/api/v1/accounts/preferences").mock(
        return_value=httpx.Response(200, json=PREFS_OFF)
    )
    respx.get(f"{BASE_URL}/api/v1/markets/US500").mock(
        return_value=httpx.Response(200, json=MARKET_US500)
    )
    respx.get(f"{BASE_URL}/api/v1/accounts").mock(
        return_value=httpx.Response(200, json=ACCOUNTS)
    )
    respx.post(f"{BASE_URL}/api/v1/positions").mock(
        return_value=httpx.Response(200, json=POSITIONS_BUY)
    )
    respx.get(f"{BASE_URL}/api/v1/confirms/o_buy_ref_123").mock(
        return_value=httpx.Response(200, json=CONFIRMS_ACCEPTED)
    )


async def _count(engine: AsyncEngine, model: type) -> int:  # type: ignore[type-arg]
    async with AsyncSession(engine) as session:
        return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


@respx.mock
async def test_run_hourly_chain_drives_news_to_a_confirmed_trade(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_all_externals()
    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    get_settings.cache_clear()

    await run_hourly_chain(engine=test_engine)

    # Phase 1: every GDELT article persisted.
    assert await _count(test_engine, News) == ARTICLE_COUNT
    # Phase 2: each relevant article produced a signal + at least one llm_call.
    assert await _count(test_engine, Signal) == ARTICLE_COUNT
    assert await _count(test_engine, LLMCall) >= ARTICLE_COUNT
    # Phase 3: one account sync, one intent, one trade (the rest hit the
    # has-active-trade guard) — and the trade reached CONFIRMED.
    assert await _count(test_engine, AccountSnapshot) == 1
    assert await _count(test_engine, TradeIntent) == 1
    assert await _count(test_engine, Trade) == 1

    async with AsyncSession(test_engine) as session:
        trade = (await session.execute(select(Trade))).scalar_one()
        assert trade.status == "CONFIRMED"
        assert trade.broker_deal_reference == "o_buy_ref_123"
        assert trade.broker_order_id == "00DEAL123"
        assert trade.direction == "BUY"

        # Every signal was marked processed, even those that produced no intent.
        unprocessed = (
            await session.execute(
                select(func.count()).select_from(Signal).where(
                    Signal.processed_at.is_(None)
                )
            )
        ).scalar_one()
        assert unprocessed == 0


@respx.mock
async def test_rerun_creates_no_second_trade(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second tick immediately after must not open a second trade — signals are
    already processed and the asset already has an active trade."""
    _mock_all_externals()
    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    get_settings.cache_clear()

    await run_hourly_chain(engine=test_engine)
    await run_hourly_chain(engine=test_engine)

    assert await _count(test_engine, Trade) == 1
    assert await _count(test_engine, TradeIntent) == 1
