# [review:need-review] integ-tests-llm
# summary: stage-1 filter + classifier pipeline over a scripted `claude -p` runner
#          (was respx-mocked Ollama/OpenAI); GET /api/signals with the CSRF header.
"""Integration: stage-1 classifier pipeline + GET /api/signals.

Boundary: testcontainers Postgres + a scripted Claude CLI runner (see
`_claude_fakes`) + ASGITransport FastAPI.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import LLMCall, NewsClassification, Signal
from src.analysis.repo import today_cost_usd
from src.analysis.schemas import Outcome
from src.analysis.services import AnalysisServiceImpl
from src.news.models import News
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

from tests.integration._claude_fakes import (
    FILTER_MODEL_LABEL,
    FakeClaudeCLI,
    Verdict,
    make_service,
    wire_cli,
)

RELEVANT: Verdict = {"relevant": True, "confidence": 0.85, "impact": 0.8}
IRRELEVANT: Verdict = {"relevant": False, "confidence": 0.9, "impact": 0.1}


def _classification(
    *, asset: str = "US500", direction: str = "BUY", confidence: float = 0.8
) -> Verdict:
    return {"asset": asset, "direction": direction, "confidence": confidence}


# ── fixtures ────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> AsyncIterator[None]:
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


def _svc(
    engine: AsyncEngine, fake: FakeClaudeCLI, monkeypatch: pytest.MonkeyPatch
) -> AnalysisServiceImpl:
    svc = make_service(engine)
    wire_cli(svc, fake, monkeypatch)
    return svc


async def _classify(engine: AsyncEngine, svc: AnalysisServiceImpl, news_id: int) -> Outcome:
    async with AsyncSession(engine) as session:
        news = await session.get(News, news_id)
        assert news is not None
        return await svc.classify_and_persist(news)


async def _rows(
    engine: AsyncEngine,
) -> tuple[list[LLMCall], list[NewsClassification], list[Signal]]:
    async with AsyncSession(engine) as session:
        calls = list((await session.execute(select(LLMCall))).scalars())
        classifications = list((await session.execute(select(NewsClassification))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())
    return calls, classifications, signals


# ── tests ────────────────────────────────────────────────────────────────────


async def test_relevant_news_produces_classification_only(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filter relevant + classifier US500 BUY -> classification row, no signal
    (stage-2 consilium is the only signal producer per ADR-0024)."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(filter_verdict=RELEVANT, classifier_verdict=_classification())

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)
    result = outcome.classification

    assert result is not None
    assert result.asset == "US500"
    assert result.direction == "BUY"
    assert result.confidence == Decimal("0.8")

    calls, classifications, signals = await _rows(test_engine)
    # Two rows: the filter verdict and the classification. The classifier
    # used to write only into `news_classifications`, so the daily budget —
    # which reads `llm_calls` — never saw it (run11-19).
    assert {c.decision for c in calls} == {"relevant", "classifier"}
    # Subscription calls are free: nothing lands against the daily budget.
    assert all(c.cost_usd == 0 for c in calls)
    assert len(classifications) == 1
    assert classifications[0].asset == "US500"
    assert classifications[0].direction == "BUY"
    assert classifications[0].model == FILTER_MODEL_LABEL
    # ADR-0024: signals only come from stage 2, not the classifier.
    assert signals == []


async def test_irrelevant_news_writes_only_filter_row(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filter irrelevant -> no classification; only the filter llm_calls row."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(filter_verdict=IRRELEVANT, classifier_verdict=_classification())

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)

    assert outcome.classification is None
    assert fake.count("asset") == 0
    calls, classifications, signals = await _rows(test_engine)
    assert len(calls) == 1
    assert calls[0].decision == "irrelevant"
    assert classifications == []
    assert signals == []


async def test_relevant_but_low_impact_is_gated_out(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate is `impact`, not the boolean: relevant at impact below the
    threshold is recorded as irrelevant and never reaches the classifier."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(
        filter_verdict={"relevant": True, "confidence": 0.95, "impact": 0.3},
        classifier_verdict=_classification(),
    )

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)

    assert outcome.classification is None
    assert fake.count("asset") == 0
    calls, classifications, _ = await _rows(test_engine)
    assert [c.decision for c in calls] == ["irrelevant"]
    assert calls[0].impact == Decimal("0.3")
    assert classifications == []


async def test_filter_cli_down_fail_closed(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI failure on the filter -> fail-closed: no classification, one
    `filter_down_fail_closed` row stamped with the CLI filter model."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(down=True)

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)

    assert outcome.classification is None
    calls, classifications, _ = await _rows(test_engine)
    assert len(calls) == 1
    assert calls[0].decision == "filter_down_fail_closed"
    assert calls[0].model == FILTER_MODEL_LABEL
    assert classifications == []


async def test_classifier_cli_down_fails_in_band(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filter passes, classifier call fails -> Outcome.fail, filter row kept,
    no classification row (the news stays unanalyzed for the next tick)."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(filter_verdict=RELEVANT, classifier_verdict=None)

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)

    assert outcome.classification is None
    assert outcome.error == "classifier_unavailable"
    calls, classifications, _ = await _rows(test_engine)
    assert [c.decision for c in calls] == ["relevant"]
    assert classifications == []


async def test_classifier_none_writes_classification_no_signal(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Classifier returns asset=NONE -> classification row (asset NULL); no signal."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(
        filter_verdict=RELEVANT,
        classifier_verdict=_classification(asset="NONE", direction="NONE", confidence=0.0),
    )

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)
    result = outcome.classification

    assert result is not None
    assert result.asset is None
    assert result.direction is None
    _, classifications, signals = await _rows(test_engine)
    assert len(classifications) == 1
    assert classifications[0].asset is None
    assert signals == []


async def test_classifier_hallucinated_asset_collapses_to_none(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Out-of-set asset (e.g. USDJPY) is rejected as a hallucination -> asset=None.

    The JSON schema constrains the model in production; the fake bypasses it,
    which is exactly what exercises the adapter-side guard.
    """
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(
        filter_verdict=RELEVANT,
        classifier_verdict=_classification(asset="USDJPY", direction="BUY", confidence=0.9),
    )

    outcome = await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)
    result = outcome.classification

    assert result is not None
    assert result.asset is None
    _, classifications, signals = await _rows(test_engine)
    assert len(classifications) == 1
    assert classifications[0].asset is None
    assert signals == []


async def test_per_asset_classification_for_gold(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GOLD verdict lands in news_classifications with asset='GOLD' — proves
    per-asset routing at the classifier stage (no signal yet — ADR-0024)."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(
        filter_verdict=RELEVANT,
        classifier_verdict=_classification(asset="GOLD", direction="SELL", confidence=0.7),
    )

    await _classify(test_engine, _svc(test_engine, fake, monkeypatch), news_id)

    _, classifications, signals = await _rows(test_engine)
    assert len(classifications) == 1
    assert classifications[0].asset == "GOLD"
    assert classifications[0].direction == "SELL"
    assert signals == []


async def test_idempotency_skips_already_classified(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second call on the same news is a no-op — no second CLI round trip,
    UNIQUE(news_id) holds."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(filter_verdict=RELEVANT, classifier_verdict=_classification())
    svc = _svc(test_engine, fake, monkeypatch)

    first = await _classify(test_engine, svc, news_id)
    second = await _classify(test_engine, svc, news_id)

    assert first.classification is not None
    # Idempotent skip: classification is None (the row already existed).
    assert second.classification is None
    assert len(fake.calls) == 2  # filter + classifier, first call only
    _, classifications, signals = await _rows(test_engine)
    assert len(classifications) == 1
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


async def test_capture_path_persists_filter_scores_and_raw_response(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filter row: confidence, impact, tokens and raw_response populated.
    Classification row: raw_response carries the verdict. Happy-path INFO
    logs are emitted."""
    news_id = await _insert_news(test_engine)
    fake = FakeClaudeCLI(filter_verdict=RELEVANT, classifier_verdict=_classification())
    svc = _svc(test_engine, fake, monkeypatch)

    svc_logger = logging.getLogger("src.analysis.services")
    capture = _RecordCapture()
    original_level = svc_logger.level
    svc_logger.addHandler(capture)
    svc_logger.setLevel(logging.INFO)
    try:
        await _classify(test_engine, svc, news_id)
    finally:
        svc_logger.removeHandler(capture)
        svc_logger.setLevel(original_level)

    calls, classifications, _ = await _rows(test_engine)
    filter_row = next(c for c in calls if c.decision == "relevant")
    assert filter_row.qwen_confidence == Decimal("0.85")
    assert filter_row.impact == Decimal("0.8")
    assert filter_row.raw_response == RELEVANT
    assert filter_row.prompt_tokens == 40
    assert filter_row.prompt_text is not None

    assert len(classifications) == 1
    assert classifications[0].raw_response["asset"] == "US500"
    assert classifications[0].raw_response["direction"] == "BUY"

    info_messages = [r.getMessage() for r in capture.records if r.levelno == logging.INFO]
    assert any("claude filter" in m for m in info_messages)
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
