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

from src.analysis.api import (
    AnalysisService,
    analysis_service_cm,
    filter_unanalyzed_news_ids,
    save_signal,
)
from src.execution.api import execution_service_cm
from src.news.api import News, fetch_and_store_capi, list_recent_news
from src.orchestrator import progress
from src.portfolio.api import portfolio_service_cm
from src.risk.api import risk_service_cm
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_KEY = 1001
# Phase 3 pulls unprocessed signals in batches; Phase 2 is unbounded (below).
_SIGNAL_BATCH_LIMIT = 50
# Phase 2 processes every unanalyzed news item — no cap. This ceiling only bounds
# how far back into the `news` table a single tick looks for candidates.
_RECENT_NEWS_CEILING = 1000
# Slice #1 trades a single asset (S&P 500). 4c moves this into execution.asset_mapping.
_SPY_EPIC = ["US500", "GOLD", "OIL_CRUDE"]


async def run_hourly_chain(engine: AsyncEngine | None = None) -> None:
    """Fetch news, then run LLM analysis on unprocessed articles.

    Safe to call concurrently — only1 one process proceeds past the advisory lock.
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
                    await fetch_and_store_capi(session)
                except Exception:
                    logger.exception("phase1_news_fetch_failed -- continuing to analysis")

                # Phases 2 & 3 both need a Capital.com session — Phase 2 for the
                # quote in the LLM prompt (ADR-0023), Phase 3 to place orders.
                # Without broker creds, both are skipped.
                # Phase 2 processes every news item still lacking an LLM call —
                # `news` lists candidates, `analysis` filters out the analyzed
                # ones (cross-module join composed here, not in SQL — ADR-0003).
                news_list = await list_recent_news(
                    session, limit=_RECENT_NEWS_CEILING
                )
                unanalyzed_ids = await filter_unanalyzed_news_ids(
                    session, [n.id for n in news_list]
                )
                unanalyzed = [n for n in news_list if n.id in unanalyzed_ids]
                progress.set_phase("analyzing")
                # Per-epic loop is retained — `total` counts every iteration.
                progress.set_total(len(_SPY_EPIC) * len(unanalyzed))

                if settings.capital_com_api_key is None:
                    logger.info("phase2_skipped_no_capital_creds")
                    logger.info("phase3_skipped_no_capital_creds")
                else:
                    async with (
                        CapitalClient.create(settings) as capital_client,
                        analysis_service_cm(
                            session,
                            http,
                            ollama_url=settings.ollama_url,
                            qwen_model=settings.qwen_model,
                            qwen_threshold=settings.qwen_relevance_threshold,
                            daily_budget_usd=Decimal(str(settings.daily_llm_budget_usd)),
                            openai_api_key=settings.openai_api_key,
                        ) as analysis_svc,
                    ):
                        await _run_phase2(
                            session, capital_client, analysis_svc, unanalyzed
                        )
                        # Phase 3: risk -> execution over every unprocessed signal.
                        await _run_phase3(
                            session, capital_client, analysis_svc, settings
                        )
            progress.finish()
        except Exception as exc:
            progress.fail(str(exc))
            raise
        finally:
            await lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": _ADVISORY_LOCK_KEY}
            )


async def _run_phase2(
    session: AsyncSession,
    capital_client: CapitalClient,
    analysis_svc: AnalysisService,
    unanalyzed: list[News],
) -> None:
    """Phase 2: analysis fan-out — the LLM gets a fresh quote so it can emit
    absolute TP/SL prices (ADR-0023).

    Each news item is analysed once, on the first epic that reaches it; later
    epics only advance the progress bar (`total` counts every iteration). `seen`
    keeps the live feed to one entry per genuinely-processed item.
    """
    seen: set[int] = set()
    for epic in _SPY_EPIC:
        quote = await capital_client.get_quote(epic)
        for news_item in unanalyzed:
            if news_item.id in seen:
                progress.increment()
                continue
            seen.add(news_item.id)
            progress.set_current(news_item.id, news_item.title, news_item.snippet)
            signal_created = False
            item_result = "irrelevant"
            try:
                signal = await analysis_svc.score_and_analyze(news_item, quote)
                if signal is not None:
                    await save_signal(session, news_item.id, signal)
                    signal_created = True
                    item_result = (
                        f"{signal.direction.value} {signal.confidence:.2f}"
                    )
            except Exception:
                logger.exception(
                    "analysis failed for news_id=%d - skipping", news_item.id
                )
                item_result = "error"
            finally:
                progress.finish_item(item_result)
                progress.increment(signal_created=signal_created)


async def _run_phase3(
    session: AsyncSession,
    capital_client: CapitalClient,
    analysis_svc: AnalysisService,
    settings: Settings,
) -> None:
    """Phase 3: sync the account once, then run risk -> execution over every
    unprocessed signal.

    Each signal is isolated in its own try/except — one failure must not abort the
    rest of the tick (logged as a critical alert per ADR-0016 amended).
    `mark_signal_processed` runs whenever risk completes, even when it returns no
    intent, so a signal is never re-evaluated; a risk *failure* leaves it
    unprocessed for the next tick to retry.
    """
    async with (
        portfolio_service_cm(session, capital_client) as portfolio_svc,
        execution_service_cm(session, capital_client) as execution_svc,
        risk_service_cm(
            session,
            portfolio=portfolio_svc,
            execution=execution_svc,
            capital_client=capital_client,
            max_position_pct=settings.max_position_pct,
        ) as risk_svc,
    ):
        await portfolio_svc.sync_from_broker()
        signals = await analysis_svc.list_unprocessed_signals(
            session, limit=_SIGNAL_BATCH_LIMIT
        )
        for signal in signals:
            try:
                intent = await risk_svc.evaluate_and_persist(signal)
                await analysis_svc.mark_signal_processed(session, signal.id)
                if intent is not None:
                    await execution_svc.execute(intent)
            except Exception:
                logger.exception(
                    "phase3_signal_failed",
                    extra={
                        "event_class": "critical_alert",
                        # NOT "module": reserved LogRecord attribute -> KeyError.
                        "component": "orchestrator",
                        "signal_id": signal.id,
                    },
                )
