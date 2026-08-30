"""Integration: run_hourly_chain end-to-end — Phase 1 + 2 + stage-2 synth + Phase 3.

Stage-1 classifier writes one news_classifications row per relevant item; the
orchestrator groups them by asset and runs the stage-2 synthesizer once per
asset (ADR-0024). With the OpenAI mock returning a classifier-shaped payload
(no prices) for both stages, the synthesizer collapses to direction=NONE and
no signal is written — so Phase 3 still produces no trades, the run still
stamps `completed`, and asset_synthesis rows land with NULL direction.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import AssetSynthesis, LLMCall, NewsClassification, Signal
from src.execution.models import Trade, TradeIntent
from src.news.adapters.current_api import NewsParser
from src.news.models import News
from src.orchestrator import progress
from src.orchestrator.models import OrchestratorRun
from src.orchestrator.services import run_hourly_chain
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker

CASSETTES = Path(__file__).parents[1] / ".cassettes"
CURRENTS_CASSETTE = json.loads((CASSETTES / "currents_api_response.json").read_text())
QWEN_RELEVANT = json.loads((CASSETTES / "ollama_qwen_relevant.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
PREFS_OFF = json.loads(
    (CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text()
)
ARTICLE_COUNT = len(CURRENTS_CASSETTE["news"])

CURRENTS_SEARCH_URL = "https://api.currentsapi.services/v1/search"
OLLAMA_URL = "http://localhost:11434/api/generate"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
BASE_URL = "https://demo-api-capital.backend-capital.com"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}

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


def _classifier_payload(asset: str = "US500", direction: str = "BUY") -> dict[str, object]:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {"asset": asset, "direction": direction, "confidence": 0.8}
                    ),
                }
            }
        ],
        "usage": {"prompt_tokens": 40, "completion_tokens": 8},
    }


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
def configured_env(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("CURRENT_API_KEY", "test-currents-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def widen_news_window_for_cassette(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cassette `published_at` values are static March-2026 timestamps, so the
    production trailing window (9h, run11-12) would exclude them all. Stretch
    the lookback so the cassette news fall inside the windowed read."""
    monkeypatch.setattr(
        "src.orchestrator.services._NEWS_WINDOW_LOOKBACK",
        timedelta(days=3650),
    )


@pytest.fixture(autouse=True)
def stub_article_scraper(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_fetch(
        self: NewsParser, http: object, url: str | None
    ) -> str | None:
        return f"stub full text for {url}"

    monkeypatch.setattr(NewsParser, "fetch", _fake_fetch)


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    statements = (
        "DELETE FROM trades",
        "DELETE FROM trade_intents",
        "DELETE FROM account_snapshots",
        "DELETE FROM asset_synthesis",
        "DELETE FROM signals",
        "DELETE FROM news_classifications",
        "DELETE FROM llm_calls",
        "DELETE FROM news",
        "DELETE FROM orchestrator_runs",
    )
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))
        await conn.execute(
            text(
                "INSERT INTO capital_com_epics (epic, tradeable) VALUES"
                " ('US500', true), ('GOLD', true), ('OIL_CRUDE', true)"
                " ON CONFLICT (epic) DO UPDATE SET tradeable = EXCLUDED.tradeable"
            )
        )
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


MARKET_US500 = json.loads((CASSETTES / "capital_com_market_us500.json").read_text())


def _mock_all_externals() -> None:
    respx.get(CURRENTS_SEARCH_URL).mock(
        return_value=httpx.Response(200, json=CURRENTS_CASSETTE)
    )
    respx.post(OLLAMA_URL).mock(return_value=httpx.Response(200, json=QWEN_RELEVANT))
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(200, json=_classifier_payload(asset="US500"))
    )
    respx.post(f"{BASE_URL}/api/v1/session").mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(f"{BASE_URL}/api/v1/accounts/preferences").mock(
        return_value=httpx.Response(200, json=PREFS_OFF)
    )
    respx.get(f"{BASE_URL}/api/v1/accounts").mock(
        return_value=httpx.Response(200, json=ACCOUNTS)
    )
    # Stage-2 synthesizer fetches a live quote per asset; classifier in this
    # cassette routes every news to US500, so only that market is queried.
    respx.get(f"{BASE_URL}/api/v1/markets/US500").mock(
        return_value=httpx.Response(200, json=MARKET_US500)
    )


async def _count(engine: AsyncEngine, model: type) -> int:  # type: ignore[type-arg]
    async with AsyncSession(engine) as session:
        return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


def _set_capital_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    get_settings.cache_clear()


@respx.mock
async def test_run_hourly_chain_classifies_news_and_stamps_run(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end: news ingested, every relevant item classified, stage-2
    synthesizer runs once for the only asset picked (US500) and collapses to
    NONE (the mock returns a classifier-shaped payload with no prices), no
    signals or trades produced, orchestrator_runs stamped `completed`."""
    _mock_all_externals()
    _set_capital_env(monkeypatch)

    await run_hourly_chain(engine=test_engine)

    assert await _count(test_engine, News) == ARTICLE_COUNT
    assert await _count(test_engine, NewsClassification) == ARTICLE_COUNT
    assert await _count(test_engine, LLMCall) >= ARTICLE_COUNT
    # Synthesizer ran once (one asset in the classified set), wrote one
    # asset_synthesis row with direction NULL (NONE), no signal linked.
    assert await _count(test_engine, AssetSynthesis) == 1
    assert await _count(test_engine, Signal) == 0
    assert await _count(test_engine, TradeIntent) == 0
    assert await _count(test_engine, Trade) == 0

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
        assert synths[0].asset == "US500"
        assert synths[0].direction is None
        assert synths[0].signal_id is None

        runs = list((await session.execute(select(OrchestratorRun))).scalars())
        assert len(runs) == 1
        assert runs[0].status == "completed"
        assert runs[0].finished_at is not None


@respx.mock
async def test_progress_feed_covers_every_unanalyzed_news_item(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 2 processes every unanalyzed news; the live feed carries one entry
    per item, each with the classifier's asset badge."""
    _mock_all_externals()
    _set_capital_env(monkeypatch)

    await run_hourly_chain(engine=test_engine)

    snap = progress.snapshot()
    assert snap["phase"] == "done"
    assert snap["total"] == ARTICLE_COUNT
    assert snap["done"] == snap["total"]
    assert snap["current"] is None
    assert len(snap["feed"]) == ARTICLE_COUNT
    item = snap["feed"][0]
    # FeedItem core fields the UI relies on; drill-down fields are
    # additionally present but covered in test_progress_feed.
    assert {"news_id", "title", "snippet", "result", "asset"} <= set(item)
    assert item["asset"] == "US500"
    assert item["result"].startswith("BUY ")


@respx.mock
async def test_rerun_no_duplicate_classifications(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A second tick sees every news already analyzed: no extra classification
    rows, no extra signals; the synthesizer is keyed on (tick_id, asset), so
    each tick writes its own asset_synthesis row."""
    _mock_all_externals()
    _set_capital_env(monkeypatch)

    await run_hourly_chain(engine=test_engine)
    classifications_after_first = await _count(test_engine, NewsClassification)
    signals_after_first = await _count(test_engine, Signal)
    synths_after_first = await _count(test_engine, AssetSynthesis)

    await run_hourly_chain(engine=test_engine)

    assert await _count(test_engine, NewsClassification) == classifications_after_first
    assert await _count(test_engine, Signal) == signals_after_first
    # Second tick re-classified nothing -> no new classifications -> no
    # asset_synthesis fan-out either.
    assert await _count(test_engine, AssetSynthesis) == synths_after_first
    assert await _count(test_engine, OrchestratorRun) == 2
