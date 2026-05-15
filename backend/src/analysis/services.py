"""AnalysisServiceImpl — Qwen filter -> cost cap -> GPT-4o -> clamp -> return signal."""

from __future__ import annotations

import logging
from decimal import Decimal

import httpx
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis import repo
from src.analysis.adapters.openai import OpenAIClient
from src.analysis.adapters.qwen import QwenClient
from src.analysis.schemas import Direction, SignalDTO, TradeSignal, clamp_signal
from src.news.models import News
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
    ) -> None:
        self._session = session
        self._qwen = QwenClient(http, ollama_url, qwen_model)
        self._openai = OpenAIClient(http, openai_api_key)
        self._threshold = qwen_threshold
        self._budget = daily_budget_usd

    async def score_and_analyze(self, news: News, quote: Quote) -> TradeSignal | None:
        """Run the dual-LLM pipeline for one news item against the current quote.

        Returns a clamped TradeSignal or None if the news is irrelevant,
        budget is exhausted, or an error occurs. LLM call rows are committed
        per-step so they persist regardless of later failures. `quote` is passed
        through to GPT so it can emit absolute TP/SL prices (ADR-0023).
        """
        # identity[0] reads the PK from InstanceState (always in-memory, never IO),
        # safe even when the object is expired after a prior commit on the same session.
        news_id: int = sa_inspect(news).identity[0]  # type: ignore[index]

        if await repo.has_analysis(self._session, news_id):
            return None

        news_title: str = news.title
        news_snippet: str = news.snippet
        news_text: str = news.full_text or ""

        passed = await self._run_qwen(news_id, news_title, news_snippet, news_text)
        if not passed:
            return None

        return await self._run_gpt(news_id, news_title, news_snippet, quote)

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

    async def _run_qwen(self, news_id: int, title: str, snippet: str, text: str) -> bool:
        """Call Qwen filter. Commits the llm_calls row. Returns True if news is relevant."""
        qwen_result = await self._qwen.filter(title, snippet, text=text)
        if qwen_result is None:
            await repo.record_llm_call(
                self._session,
                news_id=news_id,
                model=self._qwen.model,
                decision="qwen_down_fail_closed",
            )
            await self._session.commit()
            logger.warning("qwen down -- fail-closed for news_id=%d", news_id)
            return False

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
        logger.info(
            "qwen filter: news=%r decision=%s confidence=%.4f",
            title,
            decision,
            qwen_result.confidence,
        )
        return is_relevant

    async def _run_gpt(
        self, news_id: int, title: str, snippet: str, quote: Quote
    ) -> TradeSignal | None:
        """Budget check then GPT-4o call. Commits the llm_calls row. Returns clamped signal."""
        daily_cost = await repo.today_cost_usd(self._session)
        if daily_cost >= self._budget:
            await repo.record_llm_call(
                self._session, news_id=news_id, model="gpt-4o", decision="budget_exceeded"
            )
            await self._session.commit()
            logger.warning(
                "budget exceeded -- skipping GPT: daily=%.6f budget=%.6f news_id=%d",
                float(daily_cost),
                float(self._budget),
                news_id,
            )
            return None

        try:
            openai_result = await self._openai.generate_signal(title, snippet, quote)
        except Exception:
            await repo.record_llm_call(
                self._session, news_id=news_id, model="gpt-4o", decision="openai_error"
            )
            await self._session.commit()
            logger.exception("GPT-4o call failed for news_id=%d", news_id)
            return None

        decision = "none" if openai_result.signal.direction == Direction.NONE else "signal"
        # `clamped` / `quote_fetched_at` are set post-parse — exclude them so
        # raw_response holds exactly what the model emitted.
        raw_response = openai_result.signal.model_dump(
            mode="json", exclude={"clamped", "quote_fetched_at"}
        )
        await repo.record_llm_call(
            self._session,
            news_id=news_id,
            model="gpt-4o",
            decision=decision,
            prompt_tokens=openai_result.prompt_tokens,
            completion_tokens=openai_result.completion_tokens,
            cost_usd=openai_result.cost_usd,
            raw_response=raw_response,
        )
        await self._session.commit()
        logger.info(
            "gpt analysis: news=%r decision=%s confidence=%.4f",
            title,
            decision,
            openai_result.signal.confidence,
        )

        clamped_signal, was_clamped = clamp_signal(openai_result.signal)
        if was_clamped:
            logger.warning("signal clamped for news_id=%d", news_id)

        if clamped_signal.direction == Direction.NONE:
            return None

        return clamped_signal
