"""Unit tests for `AnalysisServiceImpl` error matrix (PRD analysis-async-
parallelization, slice 1).

Each branch of the matrix gets one focused test:
  - IntegrityError on classification insert -> Outcome.ok(existing) (idempotency race)
  - OperationalError on classification insert -> retry once in a fresh session
  - OperationalError exhausted -> raise
  - LLMTimeoutError from classifier -> Outcome.fail(reason), no DB row

The tests stub adapters with fakes and reuse the session-scoped Postgres
testcontainer + sessionmaker so we exercise the real `IntegrityError` from
the UNIQUE(news_id) constraint rather than a mock.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis import repo
from src.analysis.adapters.openai import OpenAIFilterResult
from src.analysis.exceptions import LLMTimeoutError
from src.analysis.models import NewsClassification
from src.analysis.schemas import Classification, Outcome
from src.analysis.services import AnalysisServiceImpl
from src.news.models import News
from src.settings.repo import ConsiliumConfig, SeatConfig

_SEAT = SeatConfig("sonnet")

pytestmark = pytest.mark.asyncio


# ── Fixtures: Postgres testcontainer + a freshly inserted news row ─────────


@pytest_asyncio.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(database_url)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _truncate(engine: AsyncEngine) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        for stmt in (
            "DELETE FROM news_classifications",
            "DELETE FROM llm_calls",
            "DELETE FROM news",
        ):
            await conn.execute(text(stmt))
    yield
    async with engine.begin() as conn:
        for stmt in (
            "DELETE FROM news_classifications",
            "DELETE FROM llm_calls",
            "DELETE FROM news",
        ):
            await conn.execute(text(stmt))


@pytest_asyncio.fixture
async def news_id(engine: AsyncEngine) -> int:
    """Insert one news row; return its id."""
    h = uuid.uuid4().hex.ljust(64, "x")[:64]
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet,"
                " source, published_at, fetched_at)"
                " VALUES (:h, :h, :url, 'Fed raises rates', 'Macro news',"
                " 'test', now(), now()) RETURNING id"
            ),
            {"h": h, "url": f"http://example.com/{h}"},
        )
        return int(result.scalar_one())


async def _load_news(engine: AsyncEngine, nid: int) -> News:
    async with AsyncSession(engine) as session:
        n = await session.get(News, nid)
    assert n is not None
    return n


def _sm(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


# ── Fake adapters: ignore HTTP, return canned values / raise typed errors ──


class _FakeQwen:
    """Quack-typed stand-in for QwenClient.filter()."""

    def __init__(self, *, relevant: bool = True, confidence: float = 0.9) -> None:
        self._relevant = relevant
        self._confidence = confidence

    @property
    def model(self) -> str:
        return "fake-qwen"

    async def filter(self, title: str, snippet: str, text: str) -> Any:
        class _R:
            relevant = self._relevant
            confidence = self._confidence
            prompt_tokens = 10
            completion_tokens = 1

        return _R()


class _FakeOpenAI:
    """Stand-in for OpenAIClient. Exposes `classify_relevance` (the filter
    path now routes straight to gpt-4o-mini while qwen is disabled) and
    `classify_news` (stage-1 classifier); behavior is parameterized."""

    def __init__(
        self,
        *,
        classify_result: Classification | None,
        classify_raises: type[BaseException] | None = None,
    ) -> None:
        self._classify_result = classify_result
        self._classify_raises = classify_raises

    async def classify_relevance(
        self,
        title: str,
        snippet: str,
        text: str,
        *,
        assets: tuple[str, ...] = (),
        labels: object | None = None,
        cost_tracker: object | None = None,
        themes: object = (),
    ) -> OpenAIFilterResult:
        return OpenAIFilterResult(
            relevant=True,
            confidence=0.9,
            prompt_tokens=10,
            completion_tokens=1,
            cost_usd=Decimal("0"),
        )

    async def classify_news(
        self,
        title: str,
        snippet: str,
        *,
        assets: tuple[str, ...],
        labels: object | None = None,
        cost_tracker: object | None = None,
        themes: object = (),
    ) -> Classification | None:
        if self._classify_raises is not None:
            raise self._classify_raises("simulated")
        return self._classify_result


def _make_svc(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    classify_result: Classification | None,
    classify_raises: type[BaseException] | None = None,
) -> AnalysisServiceImpl:
    svc = AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        filter_threshold=0.5,
        daily_budget_usd=Decimal("10.0"),
        classifier_assets=("US500",),
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(coordinator=_SEAT, analyst=_SEAT, critic=_SEAT, optimist=_SEAT),
        veto_threshold=0.9,
    )
    svc._filter = _FakeOpenAI(  # type: ignore[assignment]
        classify_result=classify_result, classify_raises=classify_raises
    )
    return svc


def _canned(asset: str = "US500", direction: str = "BUY") -> Classification:
    return Classification(
        asset=asset,
        direction=direction,
        confidence=Decimal("0.8"),
        model="fake-classifier",
        raw_response={"asset": asset},
        latency_ms=1,
        cost_usd=Decimal("0"),
    )


# ── Tests ──────────────────────────────────────────────────────────────────


async def test_llm_timeout_in_classifier_returns_outcome_fail(
    engine: AsyncEngine, news_id: int
) -> None:
    """LLMTimeoutError thrown by the classifier maps to Outcome.fail with a
    structured reason and no classification row written."""
    sm = _sm(engine)
    svc = _make_svc(sm, classify_result=None, classify_raises=LLMTimeoutError)
    news = await _load_news(engine, news_id)

    outcome = await svc.classify_and_persist(news)

    assert isinstance(outcome, Outcome)
    assert outcome.classification is None
    assert outcome.error is not None
    assert "LLMTimeoutError" in outcome.error
    # The filter ran and its outcome was returned in band.
    assert outcome.filter is not None
    assert outcome.filter.decision == "relevant"

    # No classification row was written, but the filter did record an llm_call.
    async with sm() as session:
        rows = (await session.execute(select(NewsClassification))).scalars().all()
    assert rows == []


async def test_integrity_error_idempotent_skip(engine: AsyncEngine, news_id: int) -> None:
    """A second classify_and_persist call on the same news short-circuits via
    `has_classification`: no second insert, Outcome.ok() with no classification."""
    sm = _sm(engine)
    canned = _canned()
    svc = _make_svc(sm, classify_result=canned)
    news = await _load_news(engine, news_id)

    first = await svc.classify_and_persist(news)
    assert first.classification is not None
    assert first.classification.asset == "US500"

    second = await svc.classify_and_persist(news)
    assert second.classification is None
    assert second.error is None

    async with sm() as session:
        rows = (await session.execute(select(NewsClassification))).scalars().all()
    assert len(rows) == 1


async def test_integrity_error_branch_returns_existing(engine: AsyncEngine, news_id: int) -> None:
    """Force the IntegrityError branch in `_persist_classification` by
    pre-inserting a conflicting row, then assert ok-with-existing."""
    sm = _sm(engine)

    # Pre-insert a classification with different values.
    async with sm() as session:
        await repo.insert_classification(
            session,
            news_id=news_id,
            asset="GOLD",
            direction="SELL",
            confidence=Decimal("0.5"),
            model="prior",
            raw_response={"prior": True},
            latency_ms=1,
            cost_usd=Decimal("0"),
        )
        await session.commit()

    canned = _canned()
    svc = _make_svc(sm, classify_result=canned)

    outcome = await svc._persist_classification(
        news_id=news_id, result=canned, filter_outcome=None, attempt=1
    )
    assert outcome.error is None
    assert outcome.classification is not None
    # Returned the EXISTING row, not the in-memory canned one.
    assert outcome.classification.asset == "GOLD"
    assert outcome.classification.direction == "SELL"

    # Still exactly one row.
    async with sm() as session:
        rows = (await session.execute(select(NewsClassification))).scalars().all()
    assert len(rows) == 1


async def test_operational_error_retries_once_then_succeeds(
    engine: AsyncEngine,
    news_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An OperationalError on the first insert triggers exactly one retry in
    a fresh session; the retry succeeds and Outcome.ok is returned."""
    sm = _sm(engine)
    canned = _canned()
    svc = _make_svc(sm, classify_result=canned)

    real_insert = repo.insert_classification
    calls = {"n": 0}

    async def flaky_insert(*args: Any, **kwargs: Any) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("INSERT", {}, Exception("simulated"))
        await real_insert(*args, **kwargs)

    monkeypatch.setattr("src.analysis.services.repo.insert_classification", flaky_insert)

    outcome = await svc._persist_classification(
        news_id=news_id, result=canned, filter_outcome=None, attempt=1
    )
    assert outcome.error is None
    assert outcome.classification is not None
    # Exactly two attempts: the failure and the retry.
    assert calls["n"] == 2

    # The retry actually wrote the row.
    async with sm() as session:
        rows = (await session.execute(select(NewsClassification))).scalars().all()
    assert len(rows) == 1


async def test_operational_error_second_failure_raises(
    engine: AsyncEngine,
    news_id: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Second OperationalError exhausts the retry budget and propagates."""
    sm = _sm(engine)
    canned = _canned()
    svc = _make_svc(sm, classify_result=canned)

    async def always_flaky(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("INSERT", {}, Exception("simulated"))

    monkeypatch.setattr("src.analysis.services.repo.insert_classification", always_flaky)

    with pytest.raises(OperationalError):
        await svc._persist_classification(
            news_id=news_id, result=canned, filter_outcome=None, attempt=1
        )
