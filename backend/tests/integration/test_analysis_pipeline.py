# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""Integration: stage-1 classifier pipeline + GET /api/signals.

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
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis.models import LLMCall, NewsClassification, Signal
from src.analysis.repo import today_cost_usd
from src.analysis.services import AnalysisServiceImpl
from src.news.models import News
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

CASSETTES = Path(__file__).parents[1] / ".cassettes"
QWEN_RELEVANT = json.loads((CASSETTES / "ollama_qwen_relevant.json").read_text())
QWEN_IRRELEVANT = json.loads((CASSETTES / "ollama_qwen_irrelevant.json").read_text())

OLLAMA_URL = "http://localhost:11434"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"


def _classifier_payload(
    *, asset: str = "US500", direction: str = "BUY", confidence: float = 0.8
) -> dict[str, object]:
    """A gpt-4o-mini chat-completion body carrying a stage-1 classification."""
    return {
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "asset": asset,
                            "direction": direction,
                            "confidence": confidence,
                        }
                    ),
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 40, "completion_tokens": 8, "total_tokens": 48},
    }


def _openai_filter_response(*, relevant: bool, confidence: float) -> dict[str, object]:
    return {
        "choices": [
            {"message": {"content": json.dumps({"relevant": relevant, "confidence": confidence})}}
        ],
        "usage": {"prompt_tokens": 180, "completion_tokens": 12},
    }


# ── fixtures ────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    """Wipe per-test state and seed the three tradeable epics."""
    statements = (
        "DELETE FROM trades",
        "DELETE FROM trade_intents",
        "DELETE FROM signals",
        "DELETE FROM news_classifications",
        "DELETE FROM llm_calls",
        "DELETE FROM news",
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


async def _insert_news(
    engine: AsyncEngine,
    *,
    url_hash: str = "a" * 64,
    url: str = "https://example.com/fed-news",
    title: str = "Fed raises rates aggressively",
) -> int:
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
    engine: AsyncEngine,
    http: httpx.AsyncClient,
    **overrides: object,
) -> AnalysisServiceImpl:
    defaults: dict[str, object] = {
        "sessionmaker": async_sessionmaker(
            bind=engine, expire_on_commit=False, autoflush=False
        ),
        "http": http,
        "ollama_url": OLLAMA_URL,
        "qwen_model": "qwen2.5:3b-instruct",
        "qwen_threshold": 0.6,
        "daily_budget_usd": Decimal("10.0"),
        "openai_api_key": "test-key",
        "classifier_assets": ("US500", "GOLD", "OIL_CRUDE"),
    }
    return AnalysisServiceImpl(**(defaults | overrides))  # type: ignore[arg-type]


# ── tests ────────────────────────────────────────────────────────────────────


@respx.mock
async def test_relevant_news_produces_classification_only(test_engine: AsyncEngine) -> None:
    """Qwen relevant + classifier US500 BUY -> classification row, no signal
    (stage-2 synthesizer is the only signal producer per ADR-0024)."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_classifier_payload(asset="US500"))
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        outcome = await _make_svc(test_engine, http).classify_and_persist(news)
        result = outcome.classification

    assert result is not None
    assert result.asset == "US500"
    assert result.direction == "BUY"
    assert result.confidence == Decimal("0.8")

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
        classifications = list((await session.execute(select(NewsClassification))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())

    # Two rows now: the filter verdict and the classification. The classifier
    # used to write only into `news_classifications`, so the daily budget —
    # which reads `llm_calls` — never saw its spend (run11-19).
    assert {c.decision for c in calls} == {"relevant", "classifier"}
    assert len(classifications) == 1
    assert classifications[0].asset == "US500"
    assert classifications[0].direction == "BUY"
    # ADR-0024: signals only come from stage-2 synthesizer, not classifier.
    assert signals == []


@respx.mock
async def test_irrelevant_news_writes_only_filter_row(test_engine: AsyncEngine) -> None:
    """Qwen irrelevant -> None; only the qwen llm_calls row written."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_IRRELEVANT)
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        outcome = await _make_svc(test_engine, http).classify_and_persist(news)
        result = outcome.classification

    assert result is None

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
        classifications = list((await session.execute(select(NewsClassification))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())

    assert len(calls) == 1
    assert calls[0].decision == "irrelevant"
    assert classifications == []
    assert signals == []


@respx.mock
async def test_qwen_down_falls_back_to_openai_filter(test_engine: AsyncEngine) -> None:
    """Qwen down -> gpt-4o-mini fallback irrelevant verdict -> single fallback row."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(
            200, json=_openai_filter_response(relevant=False, confidence=0.2)
        )
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        outcome = await _make_svc(test_engine, http).classify_and_persist(news)
        result = outcome.classification

    assert result is None

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    assert len(calls) == 1
    assert calls[0].model == "gpt-4o-mini"
    assert calls[0].decision == "irrelevant"


@respx.mock
async def test_filter_both_down_fail_closed(test_engine: AsyncEngine) -> None:
    """Both filter tiers down -> fail-closed: None, filter_down_fail_closed row."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        outcome = await _make_svc(test_engine, http).classify_and_persist(news)
        result = outcome.classification

    assert result is None

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
    assert len(calls) == 1
    assert calls[0].decision == "filter_down_fail_closed"


@respx.mock
async def test_classifier_none_writes_classification_no_signal(test_engine: AsyncEngine) -> None:
    """Classifier returns asset=NONE -> classification row (asset NULL); no signal."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json=_classifier_payload(asset="NONE", direction="NONE", confidence=0.0),
        )
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        outcome = await _make_svc(test_engine, http).classify_and_persist(news)
        result = outcome.classification

    assert result is not None
    assert result.asset is None
    assert result.direction is None

    async with AsyncSession(test_engine) as session:
        classifications = list((await session.execute(select(NewsClassification))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())

    assert len(classifications) == 1
    assert classifications[0].asset is None
    assert signals == []


@respx.mock
async def test_classifier_hallucinated_asset_collapses_to_none(test_engine: AsyncEngine) -> None:
    """Out-of-set asset (e.g. USDJPY) is rejected as a hallucination -> asset=None."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    # The strict JSON schema in the adapter constrains the model in production,
    # but the test mock bypasses schema enforcement — this still exercises the
    # adapter-side guard against unexpected values.
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(
            200, json=_classifier_payload(asset="USDJPY", direction="BUY", confidence=0.9)
        )
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        outcome = await _make_svc(test_engine, http).classify_and_persist(news)
        result = outcome.classification

    assert result is not None
    assert result.asset is None

    async with AsyncSession(test_engine) as session:
        classifications = list(
            (await session.execute(select(NewsClassification))).scalars()
        )
        signals = list((await session.execute(select(Signal))).scalars())
    # Hallucinated asset is dropped: classification asset is NULL, no signal.
    assert len(classifications) == 1
    assert classifications[0].asset is None
    assert signals == []


@respx.mock
async def test_per_asset_classification_for_gold(test_engine: AsyncEngine) -> None:
    """GOLD verdict lands in news_classifications with asset='GOLD' — proves
    per-asset routing at the classifier stage (no signal yet — ADR-0024)."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(
            200, json=_classifier_payload(asset="GOLD", direction="SELL", confidence=0.7)
        )
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        await _make_svc(test_engine, http).classify_and_persist(news)

    async with AsyncSession(test_engine) as session:
        classifications = list(
            (await session.execute(select(NewsClassification))).scalars()
        )
        signals = list((await session.execute(select(Signal))).scalars())
    assert len(classifications) == 1
    assert classifications[0].asset == "GOLD"
    assert classifications[0].direction == "SELL"
    assert signals == []


@respx.mock
async def test_idempotency_skips_already_classified(test_engine: AsyncEngine) -> None:
    """A second call on the same news returns None — UNIQUE(news_id) holds."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_classifier_payload(asset="US500"))
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        svc = _make_svc(test_engine, http)
        first = await svc.classify_and_persist(news)
        second = await svc.classify_and_persist(news)

    assert first.classification is not None
    # Idempotent skip: classification is None (the row already existed).
    assert second.classification is None

    async with AsyncSession(test_engine) as session:
        classifications = list((await session.execute(select(NewsClassification))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())
    assert len(classifications) == 1
    # ADR-0024: classifier no longer writes signals.
    assert signals == []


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
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@respx.mock
async def test_capture_path_persists_qwen_confidence_and_raw_response(
    test_engine: AsyncEngine,
) -> None:
    """Qwen rows: qwen_confidence + raw_response populated. Classification row:
    raw_response carries the verdict. Happy-path INFO logs are emitted."""
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_classifier_payload(asset="US500"))
    )

    svc_logger = logging.getLogger("src.analysis.services")
    capture = _RecordCapture()
    original_level = svc_logger.level
    svc_logger.addHandler(capture)
    svc_logger.setLevel(logging.INFO)
    try:
        async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
            news = await session.get(News, news_id)
            assert news is not None
            await _make_svc(test_engine, http).classify_and_persist(news)
    finally:
        svc_logger.removeHandler(capture)
        svc_logger.setLevel(original_level)

    async with AsyncSession(test_engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
        classifications = list((await session.execute(select(NewsClassification))).scalars())
    qwen_row = next(c for c in calls if c.decision == "relevant")
    assert qwen_row.qwen_confidence == Decimal("0.85")
    assert qwen_row.raw_response == {"relevant": True, "confidence": 0.85}

    assert len(classifications) == 1
    assert classifications[0].raw_response["asset"] == "US500"
    assert classifications[0].raw_response["direction"] == "BUY"

    info_messages = [r.getMessage() for r in capture.records if r.levelno == logging.INFO]
    assert any("qwen filter" in m for m in info_messages)
    assert any("classify_news" in m for m in info_messages)


async def test_get_signals_endpoint_returns_list(database_url: str) -> None:
    """GET /api/signals returns a JSON list (empty is OK)."""
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.get("/api/signals?limit=10")

    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
