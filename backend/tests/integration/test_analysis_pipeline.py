"""Integration: analysis pipeline + GET /api/signals.

Boundary: testcontainers Postgres + respx-mocked Ollama/OpenAI + ASGITransport FastAPI.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import LLMCall
from src.analysis.repo import today_cost_usd
from src.analysis.schemas import Direction
from src.analysis.services import AnalysisServiceImpl
from src.news.models import News
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.shared.dto.quote import Quote
from src.web.main import create_app

CASSETTES = Path(__file__).parents[1] / ".cassettes"
QWEN_RELEVANT = json.loads((CASSETTES / "ollama_qwen_relevant.json").read_text())
QWEN_IRRELEVANT = json.loads((CASSETTES / "ollama_qwen_irrelevant.json").read_text())
OPENAI_SIGNAL = json.loads((CASSETTES / "openai_signal.json").read_text())
OPENAI_NONE = json.loads((CASSETTES / "openai_none.json").read_text())
OPENAI_CLAMPED = json.loads((CASSETTES / "openai_clamped.json").read_text())

OLLAMA_URL = "http://localhost:11434"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"

# Synthetic quote passed into score_and_analyze — no real CapitalClient needed.
_QUOTE = Quote(
    bid=Decimal("1.0800"), ask=Decimal("1.0802"), fetched_at=datetime.now(UTC)
)


# ── fixtures ────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    """Wipe all tables before AND after each test for cross-module isolation."""
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))


async def _insert_news(
    engine: AsyncEngine,
    *,
    url_hash: str = "a" * 64,
    url: str = "https://example.com/fed-news",
    title: str = "Fed raises rates aggressively",
) -> int:
    """Insert a news row and return its id."""
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet,"
                " source, published_at, fetched_at)"
                " VALUES (:h, :h, :url, :title, '', 'reuters', now(), now()) RETURNING id"
            ),
            {"h": url_hash, "url": url, "title": title},
        )
        return int(result.scalar_one())


def _make_svc(
    session: AsyncSession,
    http: httpx.AsyncClient,
    **overrides: object,
) -> AnalysisServiceImpl:
    defaults: dict[str, object] = {
        "session": session,
        "http": http,
        "ollama_url": OLLAMA_URL,
        "qwen_model": "qwen2.5:3b-instruct",
        "qwen_threshold": 0.6,
        "daily_budget_usd": Decimal("10.0"),
        "openai_api_key": "test-key",
    }
    return AnalysisServiceImpl(**(defaults | overrides))  # type: ignore[arg-type]


# ── tests ────────────────────────────────────────────────────────────────────


@respx.mock
async def test_relevant_news_produces_buy_signal(test_engine: AsyncEngine) -> None:
    """Qwen relevant + GPT BUY -> TradeSignal returned; llm_calls rows written."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(return_value=httpx.Response(200, json=OPENAI_SIGNAL))

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        result = await _make_svc(session, http).score_and_analyze(news, _QUOTE)

    assert result is not None
    assert result.direction == Direction.BUY
    assert result.asset == "EURUSD"

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    assert len(calls) == 2
    decisions = {c.decision for c in calls}
    assert "relevant" in decisions
    assert "signal" in decisions


@respx.mock
async def test_irrelevant_news_returns_none(test_engine: AsyncEngine) -> None:
    """Qwen irrelevant (confidence < threshold) -> None, only one llm_calls row."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_IRRELEVANT)
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        result = await _make_svc(session, http).score_and_analyze(news, _QUOTE)

    assert result is None

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    assert len(calls) == 1
    assert calls[0].decision == "irrelevant"


@respx.mock
async def test_qwen_down_fail_closed(test_engine: AsyncEngine) -> None:
    """Qwen HTTP 500 -> fail-closed: None returned, qwen_down_fail_closed row written."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        result = await _make_svc(session, http).score_and_analyze(news, _QUOTE)

    assert result is None

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    assert len(calls) == 1
    assert calls[0].decision == "qwen_down_fail_closed"


@respx.mock
async def test_budget_exceeded_skips_gpt(test_engine: AsyncEngine) -> None:
    """When daily cost >= budget, GPT call is skipped; budget_exceeded row written."""
    # Seed an existing GPT cost row for today so budget is already exceeded
    existing_id = await _insert_news(test_engine, url_hash="a" * 64)
    async with AsyncSession(test_engine) as session:
        session.add(
            LLMCall(
                news_id=existing_id,
                model="gpt-4o",
                decision="signal",
                cost_usd=Decimal("5.0"),
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()

    # Insert a fresh (unanalyzed) news with different url_hash
    unanalyzed_id = await _insert_news(
        test_engine,
        url_hash="b" * 64,
        url="https://example.com/budget-test",
        title="Budget test article",
    )
    # Qwen will say relevant; GPT should be blocked by budget
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, unanalyzed_id)
        assert news is not None
        svc = _make_svc(session, http, daily_budget_usd=Decimal("1.0"))
        result = await svc.score_and_analyze(news, _QUOTE)

    assert result is None

    async with AsyncSession(test_engine) as session:
        new_calls = list(
            (
                await session.execute(
                    select(LLMCall).where(LLMCall.news_id == unanalyzed_id)
                )
            ).scalars()
        )
    assert len(new_calls) == 2  # Qwen relevant + budget_exceeded
    decisions = {c.decision for c in new_calls}
    assert "budget_exceeded" in decisions


@respx.mock
async def test_out_of_range_values_are_clamped(test_engine: AsyncEngine) -> None:
    """GPT returns out-of-range values -> signal returned with clamped=True."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(return_value=httpx.Response(200, json=OPENAI_CLAMPED))

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        result = await _make_svc(session, http).score_and_analyze(news, _QUOTE)

    assert result is not None
    assert result.clamped is True
    assert result.confidence <= 1.0
    assert result.take_profit_pct <= 10.0
    assert result.stop_loss_pct >= 0.1


@respx.mock
async def test_gpt_none_direction_returns_none(test_engine: AsyncEngine) -> None:
    """GPT returns direction=NONE -> score_and_analyze returns None (no signal)."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(return_value=httpx.Response(200, json=OPENAI_NONE))

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        result = await _make_svc(session, http).score_and_analyze(news, _QUOTE)

    assert result is None

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    assert len(calls) == 2
    assert any(c.decision == "none" for c in calls)


@respx.mock
async def test_idempotency_skips_already_analyzed(test_engine: AsyncEngine) -> None:
    """Calling score_and_analyze twice on the same news returns None on second call."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(return_value=httpx.Response(200, json=OPENAI_SIGNAL))

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        svc = _make_svc(session, http)
        first = await svc.score_and_analyze(news, _QUOTE)
        second = await svc.score_and_analyze(news, _QUOTE)

    assert first is not None
    assert second is None  # idempotency: already has llm_calls row


async def test_today_cost_usd_excludes_yesterday(test_engine: AsyncEngine) -> None:
    """today_cost_usd sums only today's rows and ignores yesterday's."""
    news_id = await _insert_news(test_engine)
    yesterday = datetime.now(UTC) - timedelta(days=1)

    async with AsyncSession(test_engine) as session:
        session.add(
            LLMCall(
                news_id=news_id,
                model="gpt-4o",
                decision="signal",
                cost_usd=Decimal("0.100000"),
                created_at=yesterday,
            )
        )
        session.add(
            LLMCall(
                news_id=news_id,
                model="gpt-4o",
                decision="signal",
                cost_usd=Decimal("0.002000"),
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()

        cost = await today_cost_usd(session)

    assert cost == Decimal("0.002000")


class _RecordCapture(logging.Handler):
    """Collects LogRecords emitted by a specific logger during a test.

    Used instead of pytest's `caplog`, whose handler is duplicated under
    pytest-asyncio so `caplog.records` can read the wrong handler and come
    back empty even when logs were emitted.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@respx.mock
async def test_capture_path_persists_qwen_confidence_and_raw_response(
    test_engine: AsyncEngine,
) -> None:
    """Qwen rows get non-null qwen_confidence + raw_response; GPT rows get NULL
    qwen_confidence + the literal signal JSON. Happy-path INFO logs are emitted."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(return_value=httpx.Response(200, json=OPENAI_SIGNAL))

    svc_logger = logging.getLogger("src.analysis.services")
    capture = _RecordCapture()
    original_level = svc_logger.level
    svc_logger.addHandler(capture)
    svc_logger.setLevel(logging.INFO)
    try:
        async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
            news = await session.get(News, news_id)
            assert news is not None
            await _make_svc(session, http).score_and_analyze(news, _QUOTE)
    finally:
        svc_logger.removeHandler(capture)
        svc_logger.setLevel(original_level)

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    by_decision = {c.decision: c for c in calls}

    qwen_row = by_decision["relevant"]
    assert qwen_row.qwen_confidence == Decimal("0.85")
    assert qwen_row.raw_response == {"relevant": True, "confidence": 0.85}

    gpt_row = by_decision["signal"]
    assert gpt_row.qwen_confidence is None
    assert gpt_row.raw_response is not None
    assert gpt_row.raw_response["asset"] == "EURUSD"
    assert gpt_row.raw_response["direction"] == "BUY"
    assert gpt_row.raw_response["confidence"] == 0.82

    info_messages = [r.getMessage() for r in capture.records if r.levelno == logging.INFO]
    assert any("qwen filter" in m for m in info_messages)
    assert any("gpt analysis" in m for m in info_messages)


async def test_get_signals_endpoint_returns_list(database_url: str) -> None:
    """GET /api/signals returns a JSON list (empty is OK)."""
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/signals?limit=10")

    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
