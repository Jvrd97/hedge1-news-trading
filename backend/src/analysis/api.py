"""Public API for the `analysis` module (ADR-0003).

Other modules import ONLY from here — never from analysis.models, analysis.repo,
analysis.services, or analysis.adapters directly.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

import httpx

from src.analysis.repo import (
    LLMCallWithNews,
    PeriodStats,
    SignalWithNews,
    insert_signal,
    list_analyzed_news_ids,
    list_calls_by_period,
    list_recent_signals_with_news,
    period_stats,
)
from src.analysis.schemas import Direction, Period, SignalDTO, TradeSignal
from src.analysis.services import AnalysisServiceImpl

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.news.models import News
    from src.shared.dto.quote import Quote


class AnalysisService(Protocol):
    async def score_and_analyze(
        self, news: News, quote: Quote
    ) -> TradeSignal | None: ...

    async def list_unprocessed_signals(
        self, session: AsyncSession, limit: int = 50
    ) -> list[SignalDTO]: ...

    async def mark_signal_processed(
        self, session: AsyncSession, signal_id: int
    ) -> None: ...


@asynccontextmanager
async def analysis_service_cm(
    session: AsyncSession,
    http: httpx.AsyncClient,
    *,
    ollama_url: str,
    qwen_model: str,
    qwen_threshold: float,
    daily_budget_usd: Decimal,
    openai_api_key: str | None,
) -> AsyncGenerator[AnalysisService]:
    yield AnalysisServiceImpl(
        session=session,
        http=http,
        ollama_url=ollama_url,
        qwen_model=qwen_model,
        qwen_threshold=qwen_threshold,
        daily_budget_usd=daily_budget_usd,
        openai_api_key=openai_api_key,
    )


async def save_signal(
    session: AsyncSession,
    news_id: int,
    signal: TradeSignal,
) -> None:
    """Persist a TradeSignal to the signals table and commit."""
    await insert_signal(session, news_id=news_id, signal=signal)
    await session.commit()


async def list_recent_analysis(
    session: AsyncSession, limit: int = 50
) -> list[SignalWithNews]:
    """Return signals joined with news title/url, newest first."""
    return await list_recent_signals_with_news(session, limit)


async def filter_unanalyzed_news_ids(
    session: AsyncSession, news_ids: list[int]
) -> set[int]:
    """Subset of `news_ids` with no LLM call yet — the news Phase 2 must process.

    Cross-module composition entry point (ADR-0003): the orchestrator owns the
    `news` ↔ `analysis` join in Python rather than crossing table boundaries —
    `news` lists candidates, `analysis` (which owns `llm_calls`) filters them.
    """
    analyzed = await list_analyzed_news_ids(session, news_ids)
    return set(news_ids) - analyzed


__all__ = [
    "AnalysisService",
    "Direction",
    "LLMCallWithNews",
    "Period",
    "PeriodStats",
    "SignalDTO",
    "SignalWithNews",
    "TradeSignal",
    "analysis_service_cm",
    "filter_unanalyzed_news_ids",
    "list_calls_by_period",
    "list_recent_analysis",
    "period_stats",
    "save_signal",
]
