"""Integration: run_hourly_chain end-to-end — Phase 1 + 2 + 3.

Boundary: testcontainers Postgres + respx for the Currents API, Ollama, OpenAI,
and the full Capital.com surface (session / preferences / market / accounts /
positions / confirms). A real external endpoint is never called.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import LLMCall, Signal
from src.execution.models import Trade, TradeIntent
from src.news.adapters.current_api import NewsParser
from src.news.models import News
from src.orchestrator import progress
from src.orchestrator.services import _SPY_EPIC, run_hourly_chain
from src.portfolio.models import AccountSnapshot
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker

CASSETTES = Path(__file__).parents[1] / ".cassettes"
CURRENTS_CASSETTE = json.loads((CASSETTES / "currents_api_response.json").read_text())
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
ARTICLE_COUNT = len(CURRENTS_CASSETTE["news"])

CURRENTS_SEARCH_URL = "https://api.currentsapi.services/v1/search"
OLLAMA_URL = "http://localhost:11434/api/generate"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
BASE_URL = "https://demo-api-capital.backend-capital.com"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}

# A market with a fine deal-size step + a funded account, so a €-scale signal
# produces a non-zero position size.
def _market(epic: str, name: str, bid: float, offer: float) -> dict[str, object]:
    return {
        "instrument": {"epic": epic, "name": name, "currency": "USD"},
        "dealingRules": {
            "minStepDistance": {"unit": "POINTS", "value": 0.001},
            "minDealSize": {"unit": "POINTS", "value": 0.001},
            "minNormalStopOrLimitDistance": {"unit": "POINTS", "value": 0.5},
        },
        "snapshot": {"marketStatus": "TRADEABLE", "bid": bid, "offer": offer},
    }


MARKET_US500 = _market("US500", "US 500", 5440.0, 5441.0)
# Phase 2's per-epic loop fetches a quote for every epic in `_SPY_EPIC`.
MARKET_GOLD = _market("GOLD", "Gold", 2330.0, 2330.5)
MARKET_OIL = _market("OIL_CRUDE", "Crude Oil", 78.0, 78.1)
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


@pytest.fixture(autouse=True)
def configured_env(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin Settings: disable `.env`, give the Currents API a key, and rebuild the
    settings/engine caches against the testcontainer DSN. Capital.com creds are
    set per-test (they drive whether phases 2 & 3 run)."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("CURRENT_API_KEY", "test-currents-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def stub_article_scraper(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the full-text scraper so the pipeline never fetches article URLs."""

    async def _fake_fetch(self: NewsParser, url: str | None) -> str | None:
        return f"stub full text for {url}"

    monkeypatch.setattr(NewsParser, "fetch", _fake_fetch)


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
    respx.get(CURRENTS_SEARCH_URL).mock(
        return_value=httpx.Response(200, json=CURRENTS_CASSETTE)
    )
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
    respx.get(f"{BASE_URL}/api/v1/markets/GOLD").mock(
        return_value=httpx.Response(200, json=MARKET_GOLD)
    )
    respx.get(f"{BASE_URL}/api/v1/markets/OIL_CRUDE").mock(
        return_value=httpx.Response(200, json=MARKET_OIL)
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
async def test_progress_feed_covers_every_unanalyzed_news_item(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 2 runs unbounded over every unanalyzed news item: `total` reflects
    epics x news, `done` reaches it, and the live feed carries one entry per
    genuinely-processed item with its signal verdict."""
    _mock_all_externals()
    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    get_settings.cache_clear()

    await run_hourly_chain(engine=test_engine)

    snap = progress.snapshot()
    assert snap["phase"] == "done"
    # Per-epic loop is retained: total counts every (epic, news) iteration.
    assert snap["total"] == len(_SPY_EPIC) * ARTICLE_COUNT
    assert snap["done"] == snap["total"]
    # The feed carries one entry per news item (analyzed once, on the first epic).
    assert snap["current"] is None
    assert len(snap["feed"]) == ARTICLE_COUNT
    item = snap["feed"][0]
    assert set(item) == {"news_id", "title", "snippet", "result"}
    assert item["result"].startswith("BUY ")


@respx.mock
async def test_rerun_starts_feed_fresh_with_no_unanalyzed_news(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second tick finds every news already analyzed: `total` is 0 and the feed
    is empty — the run does not re-walk already-processed rows."""
    _mock_all_externals()
    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    get_settings.cache_clear()

    await run_hourly_chain(engine=test_engine)
    await run_hourly_chain(engine=test_engine)

    snap = progress.snapshot()
    assert snap["total"] == 0
    assert snap["done"] == 0
    assert snap["feed"] == []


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
