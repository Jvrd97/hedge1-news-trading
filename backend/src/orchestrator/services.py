"""run_hourly_chain — Postgres advisory lock + news ingestion + analysis fan-out.

Advisory lock is session-level (pg_try_advisory_lock) — held on a dedicated
connection (lock_conn) for the duration of the run. Data operations use a
*separate* AsyncSession/connection so they can commit independently.
"""

from __future__ import annotations

import logging
from decimal import Decimal

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from src.analysis.api import analysis_service_cm, save_signal
from src.news.adapters.gdelt import GdeltClient
from src.news.api import list_recent_news
from src.news.services import NewsServiceImpl
from src.orchestrator import progress
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import get_settings
from src.shared.db.session import get_engine

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_KEY = 1001
_ANALYSIS_LIMIT = 50
# Slice #1 trades a single asset (S&P 500). 4c moves this into execution.asset_mapping.
_SPY_EPIC = "US500"


async def run_hourly_chain(engine: AsyncEngine | None = None) -> None:
    """Fetch news, then run LLM analysis on unprocessed articles.

    Safe to call concurrently — only one process proceeds past the advisory lock.
    Updates `orchestrator.progress` so the dashboard can render a live bar.
    """
    _engine = engine or get_engine()
    settings = get_settings()

    async with _engine.connect() as lock_conn:
        result = await lock_conn.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": _ADVISORY_LOCK_KEY}
        )
        acquired: bool = bool(result.scalar())
        if not acquired:
            logger.info("hourly-chain skipped: advisory lock held by another process")
            return

        progress.start()
        try:
            async with (
                AsyncSession(_engine, expire_on_commit=False) as session,
                httpx.AsyncClient() as http,
            ):
                # Phase 1: news ingestion. Failure here must not block phase 2 —
                # we still want to analyse whatever's already in the news table.
                progress.set_phase("fetching_news")
                try:
                    gdelt = GdeltClient(http, settings.gdelt_query)
                    news_svc = NewsServiceImpl(gdelt, session)
                    await news_svc.fetch_recent()
                except Exception:
                    logger.exception("phase1_news_fetch_failed -- continuing to analysis")

                # Phase 2: analysis fan-out over recent news.
                # Each analysis needs a fresh Capital.com quote so the LLM can emit
                # absolute TP/SL prices (ADR-0023). Without broker creds there is no
                # quote, so Phase 2 is skipped entirely — Phase 3 wiring lands in 4c.
                news_list = await list_recent_news(session, limit=_ANALYSIS_LIMIT)
                progress.set_phase("analyzing")
                progress.set_total(len(news_list))

                if settings.capital_com_api_key is None:
                    logger.info("phase2_skipped_no_capital_creds")
                elif news_list:
                    async with CapitalClient.create(settings) as capital_client:
                        quote = await capital_client.get_quote(_SPY_EPIC)
                        async with analysis_service_cm(
                            session,
                            http,
                            ollama_url=settings.ollama_url,
                            qwen_model=settings.qwen_model,
                            qwen_threshold=settings.qwen_relevance_threshold,
                            daily_budget_usd=Decimal(str(settings.daily_llm_budget_usd)),
                            openai_api_key=settings.openai_api_key,
                        ) as analysis_svc:
                            for news_item in news_list:
                                signal_created = False
                                try:
                                    signal = await analysis_svc.score_and_analyze(
                                        news_item, quote
                                    )
                                    if signal is not None:
                                        await save_signal(
                                            session, news_item.id, signal
                                        )
                                        signal_created = True
                                except Exception:
                                    logger.exception(
                                        "analysis failed for news_id=%d - skipping",
                                        news_item.id,
                                    )
                                finally:
                                    progress.increment(
                                        signal_created=signal_created
                                    )
            progress.finish()
        except Exception as exc:
            progress.fail(str(exc))
            raise
        finally:
            await lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": _ADVISORY_LOCK_KEY}
            )
