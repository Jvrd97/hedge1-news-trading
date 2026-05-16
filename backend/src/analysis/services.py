"""AnalysisServiceImpl — Qwen relevance filter -> stage-1 classifier ->
stage-2 synthesizer (ADR-0024).

Two-stage flow:
  1. `classify_and_persist` runs per news item: Qwen filter (with gpt-4o-mini
     fallback per ADR-0013) -> gpt-4o-mini classifier. Persists
     `news_classifications` ONLY — signals come from stage 2.
  2. `synthesize_for_asset` runs per (tick, asset): receives the per-asset
     pack of classified news + live quote + recent OHLC + indicators, calls
     gpt-5.5 once, persists `asset_synthesis` and (on BUY/SELL) a `signals`
     row with absolute prices (ADR-0023).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from decimal import Decimal

import httpx
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis import repo
from src.analysis.adapters.openai import OpenAIClient
from src.analysis.adapters.qwen import QwenClient
from src.analysis.schemas import (
    Classification,
    ClassifiedNewsItem,
    FilterOutcome,
    SignalDTO,
    Synthesis,
)
from src.news.models import News
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)


class AnalysisServiceImpl:
    def __init__(
        self,
        *,
        session: AsyncSession,
        http: httpx.AsyncClient,
        ollama_url: str,
        qwen_model: str,
        qwen_threshold: float,
        daily_budget_usd: Decimal,
        openai_api_key: str | None,
        classifier_assets: tuple[str, ...],
    ) -> None:
        self._session = session
        self._qwen = QwenClient(http, ollama_url, qwen_model)
        self._openai = OpenAIClient(http, openai_api_key)
        self._threshold = qwen_threshold
        # `daily_budget_usd` is retained on the impl for future-budget hooks
        # (synthesizer stage in split 3/3). Stage-1 classifier is cheap enough
        # to run unconditionally.
        self._budget = daily_budget_usd
        # Live tradeable-epics set (capital_com_epics.tradeable=true) snapshot
        # taken by the orchestrator at the start of the tick. Threaded into
        # every classify_news call so the LLM schema and prompt stay in sync
        # with the broker whitelist.
        self._classifier_assets = classifier_assets
        # UI side channel — overwritten by each call to `classify_and_persist`
        # so the orchestrator can stamp filter-stage telemetry on the feed
        # without changing the public Protocol return type.
        self.last_filter_outcome: FilterOutcome | None = None

    async def classify_and_persist(
        self, news: News, tick_id: int | None = None
    ) -> Classification | None:
        """Run filter -> stage-1 classifier for one news item.

        Steps:
          1. Idempotency: news already classified -> None.
          2. Qwen relevance filter (with gpt-4o-mini fallback per ADR-0013);
             irrelevant news -> None, only the filter `llm_calls` row written.
          3. OpenAI classifier picks one of {US500, GOLD, OIL_CRUDE, NONE} plus
             direction/confidence; the verdict is written to
             `news_classifications` (UNIQUE on news_id).

        Signals are NOT written here (ADR-0024) — the stage-2 synthesizer
        aggregates per-asset classifications into a single signal per tick.

        `tick_id` is accepted but not persisted on the classification row —
        the orchestrator threads it into the synthesizer instead.
        """
        del tick_id  # threaded into synthesize_for_asset by the orchestrator
        news_id: int = sa_inspect(news).identity[0]  # type: ignore[index]
        self.last_filter_outcome = None

        if await repo.has_classification(self._session, news_id):
            return None

        news_title: str = news.title
        news_snippet: str = news.snippet
        news_text: str = news.full_text or ""

        passed = await self._run_qwen(news_id, news_title, news_snippet, news_text)
        if not passed:
            return None

        result = await self._openai.classify_news(
            news_title, news_snippet, assets=self._classifier_assets
        )
        if result is None:
            logger.warning("classify_news failed for news_id=%d", news_id)
            return None

        try:
            await repo.insert_classification(
                self._session,
                news_id=news_id,
                asset=result.asset,
                direction=result.direction,
                confidence=result.confidence,
                model=result.model,
                raw_response=result.raw_response,
                latency_ms=result.latency_ms,
                cost_usd=result.cost_usd,
            )
            await self._session.commit()
        except IntegrityError:
            # Race: another run already classified this news. Treat as success.
            await self._session.rollback()
            logger.info(
                "news already classified concurrently news_id=%d", news_id
            )
            return result

        logger.info(
            "classify_news: news=%r asset=%s direction=%s confidence=%s",
            news_title,
            result.asset,
            result.direction,
            result.confidence,
        )
        return result

    async def synthesize_for_asset(
        self,
        *,
        tick_id: int,
        asset: str,
        classified_items: list[ClassifiedNewsItem],
        quote: Quote,
        bars: list[Candle],
        rsi: Decimal | None,
        sma: Decimal | None,
    ) -> Synthesis | None:
        """Stage-2: call gpt-5.5 with the per-asset news pack + market context
        and persist the synthesis (plus a signals row when direction is
        BUY/SELL).

        Returns the Synthesis on success, None when the synthesizer is down
        (fail-closed) or when the (tick, asset) is already synthesized.

        Idempotency: UNIQUE(tick_id, asset) on asset_synthesis; an
        IntegrityError on re-run is caught and treated as success.
        """
        if not classified_items:
            return None

        news_items: list[tuple[str, str, str, Decimal]] = [
            (item.title, item.snippet, item.direction, item.confidence)
            for item in classified_items
        ]
        synthesis = await self._openai.synthesize(
            asset=asset,
            news_items=news_items,
            quote=quote,
            bars=bars,
            rsi=rsi,
            sma=sma,
        )
        if synthesis is None:
            logger.warning(
                "synthesize down for asset=%s tick_id=%d -- fail-closed",
                asset,
                tick_id,
            )
            return None

        # Pick the representative news_id for the signal row: highest classifier
        # confidence wins; ties broken by news_id order from the input list.
        primary = max(
            classified_items,
            key=lambda item: (item.confidence, -item.news_id),
        )

        try:
            signal_id = await repo.persist_synthesis(
                self._session,
                tick_id=tick_id,
                synthesis=synthesis,
                primary_news_id=primary.news_id,
            )
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            logger.info(
                "asset already synthesized concurrently tick_id=%d asset=%s",
                tick_id,
                asset,
            )
            return synthesis

        logger.info(
            "synthesize: tick=%d asset=%s direction=%s confidence=%s",
            tick_id,
            asset,
            synthesis.direction,
            synthesis.confidence,
        )
        # Stamp the freshly-inserted signal_id on the returned Synthesis so
        # the orchestrator can later flip its progress-footer status once
        # Phase 3 evaluates it.
        return replace(synthesis, signal_id=signal_id)

    async def list_unprocessed_signals(
        self, session: AsyncSession, limit: int = 50
    ) -> list[SignalDTO]:
        """Signals not yet consumed by Phase 3, oldest first."""
        return await repo.list_unprocessed_signals(session, limit)

    async def mark_signal_processed(
        self, session: AsyncSession, signal_id: int
    ) -> None:
        """Stamp a signal as processed and commit, so it is not re-evaluated."""
        await repo.mark_signal_processed(session, signal_id)
        await session.commit()

    async def _run_qwen(
        self, news_id: int, title: str, snippet: str, text: str
    ) -> bool:
        """Run the relevance filter. Qwen is the primary tier; gpt-4o-mini is the
        fallback when Qwen is down (ADR-0013). Commits the llm_calls row. Returns
        True if news is relevant."""
        qwen_result = await self._qwen.filter(title, snippet, text=text)
        if qwen_result is None:
            logger.warning(
                "qwen down -- falling back to gpt-4o-mini filter for news_id=%d",
                news_id,
            )
            return await self._run_openai_filter_fallback(
                news_id, title, snippet, text
            )

        is_relevant = qwen_result.relevant and qwen_result.confidence >= self._threshold
        decision = "relevant" if is_relevant else "irrelevant"
        await repo.record_llm_call(
            self._session,
            news_id=news_id,
            model=self._qwen.model,
            decision=decision,
            prompt_tokens=qwen_result.prompt_tokens,
            completion_tokens=qwen_result.completion_tokens,
            qwen_confidence=Decimal(str(qwen_result.confidence)),
            raw_response={
                "relevant": qwen_result.relevant,
                "confidence": qwen_result.confidence,
            },
        )
        await self._session.commit()
        self.last_filter_outcome = FilterOutcome(
            decision=decision,
            model=self._qwen.model,
            confidence=float(qwen_result.confidence),
        )
        logger.info(
            "qwen filter: news=%r decision=%s confidence=%.4f",
            title,
            decision,
            qwen_result.confidence,
        )
        return is_relevant

    async def _run_openai_filter_fallback(
        self, news_id: int, title: str, snippet: str, text: str
    ) -> bool:
        """ADR-0013 fallback tier — gpt-4o-mini relevance filter. Commits the
        llm_calls row. Fail-closed (returns False) if this tier is also down."""
        result = await self._openai.classify_relevance(title, snippet, text)
        if result is None:
            await repo.record_llm_call(
                self._session,
                news_id=news_id,
                model="gpt-4o-mini",
                decision="filter_down_fail_closed",
            )
            await self._session.commit()
            self.last_filter_outcome = FilterOutcome(
                decision="filter_down_fail_closed",
                model="gpt-4o-mini",
                confidence=None,
            )
            logger.warning(
                "qwen + openai filter both down -- fail-closed for news_id=%d",
                news_id,
            )
            return False

        is_relevant = result.relevant and result.confidence >= self._threshold
        decision = "relevant" if is_relevant else "irrelevant"
        await repo.record_llm_call(
            self._session,
            news_id=news_id,
            model="gpt-4o-mini",
            decision=decision,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cost_usd=result.cost_usd,
            qwen_confidence=Decimal(str(result.confidence)),
            raw_response={
                "relevant": result.relevant,
                "confidence": result.confidence,
            },
        )
        await self._session.commit()
        self.last_filter_outcome = FilterOutcome(
            decision=decision,
            model="gpt-4o-mini",
            confidence=float(result.confidence),
        )
        logger.info(
            "openai filter fallback: news=%r decision=%s confidence=%.4f",
            title,
            decision,
            result.confidence,
        )
        return is_relevant
