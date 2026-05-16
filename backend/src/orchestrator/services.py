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
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.analysis.api import (
    AnalysisService,
    ClassifiedNewsItem,
    analysis_service_cm,
    filter_unanalyzed_news_ids,
    get_classifier_assets,
)
from src.execution.api import execution_service_cm
from src.news.api import News, fetch_and_store_capi, list_recent_news
from src.orchestrator import progress, repo
from src.orchestrator.progress import SynthNewsRef
from src.portfolio.api import portfolio_service_cm
from src.prices.api import get_history as prices_get_history
from src.prices.api import prices_service_cm
from src.prices.api import rsi as prices_rsi
from src.prices.api import sma as prices_sma
from src.risk.api import risk_service_cm
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    CapitalTransportError,
)
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_KEY = 1001
# Phase 3 pulls unprocessed signals in batches; Phase 2 is unbounded (below).
_SIGNAL_BATCH_LIMIT = 50
# Phase 2 processes every unanalyzed news item — no cap. This ceiling only bounds
# how far back into the `news` table a single tick looks for candidates.
_RECENT_NEWS_CEILING = 1000
# Stage-2 synthesizer market-data window per asset.
_SYNTH_BAR_RESOLUTION = "HOUR"
_SYNTH_BAR_LIMIT = 24
_SYNTH_RSI_PERIOD = 14
_SYNTH_SMA_PERIOD = 20
# How many hourly bars to refresh at the start of each chain. Must comfortably
# exceed _SYNTH_SMA_PERIOD so RSI/SMA can compute right after a cold start.
_HOURLY_REFRESH_MAX_BARS = 48


async def run_hourly_chain(engine: AsyncEngine | None = None) -> None:
    """Fetch news, then run LLM analysis on unprocessed articles.

    Safe to call concurrently — only one process proceeds past the advisory lock.
    Each successful acquisition writes one `orchestrator_runs` row (running ->
    completed/failed). Updates `orchestrator.progress` so the dashboard can
    render a live bar.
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
        tick_id: int | None = None
        try:
            async with (
                AsyncSession(_engine, expire_on_commit=False) as session,
                httpx.AsyncClient() as http,
            ):
                tick_id = await repo.create_run(session)

                # Phase 1: news ingestion. Failure here must not block phase 2 —
                # we still want to analyse whatever's already in the news table.
                progress.set_phase("fetching_news")
                try:
                    await fetch_and_store_capi(session)
                except Exception:
                    logger.exception("phase1_news_fetch_failed -- continuing to analysis")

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
                # Snapshot the live tradeable-epics set once per tick. Used
                # both by the classifier prompt and by the UI to render
                # asset columns dynamically.
                classifier_assets = await get_classifier_assets(session)
                progress.set_classifier_assets(list(classifier_assets))
                progress.set_phase("analyzing")
                progress.set_total(len(unanalyzed))

                # Sessionmaker bound to the chain's engine — passed to
                # `analysis_service_cm` so each per-unit coroutine inside
                # the analysis service owns its own session (slice 1).
                analysis_sessionmaker = async_sessionmaker(
                    bind=_engine, expire_on_commit=False, autoflush=False
                )
                async with analysis_service_cm(
                    analysis_sessionmaker,
                    http,
                    ollama_url=settings.ollama_url,
                    qwen_model=settings.qwen_model,
                    qwen_threshold=settings.qwen_relevance_threshold,
                    daily_budget_usd=Decimal(str(settings.daily_llm_budget_usd)),
                    openai_api_key=settings.openai_api_key,
                    classifier_assets=classifier_assets,
                ) as analysis_svc:
                    classifications_by_asset = await _run_phase2(
                        analysis_svc, unanalyzed, tick_id
                    )

                    # Synth (stage 2) and Phase 3 both need the broker session —
                    # synth needs the live quote, Phase 3 needs sizing/orders.
                    # Skip both cleanly when creds are absent.
                    if settings.capital_com_api_key is None:
                        logger.info("synth_and_phase3_skipped_no_capital_creds")
                    else:
                        async with CapitalClient.create(settings) as capital_client:
                            await _refresh_hourly_bars(session, capital_client)
                            await _run_phase2_synth(
                                session,
                                capital_client,
                                analysis_svc,
                                tick_id,
                                classifications_by_asset,
                            )
                            await _run_phase3(
                                session, capital_client, analysis_svc, settings
                            )

                await repo.mark_completed(session, tick_id)
            progress.finish()
        except Exception as exc:
            progress.fail(str(exc))
            if tick_id is not None:
                # Use a fresh session so a poisoned transaction doesn't block
                # the failure stamp.
                async with AsyncSession(_engine, expire_on_commit=False) as fs:
                    try:
                        await repo.mark_failed(fs, tick_id, str(exc))
                    except Exception:
                        logger.exception("orchestrator_run_mark_failed_failed")
            raise
        finally:
            await lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": _ADVISORY_LOCK_KEY}
            )


async def _refresh_hourly_bars(
    session: AsyncSession, capital_client: CapitalClient
) -> None:
    """Top up recent hourly bars so synth's RSI/SMA can compute on fresh data.

    There is no standalone hourly-backfill cron in v1, so the chain refreshes
    its own input. Failures are swallowed — synth will fall back to whatever
    bars are already stored.
    """
    try:
        async with prices_service_cm(session, capital_client) as prices_svc:
            await prices_svc.backfill(
                resolution=_SYNTH_BAR_RESOLUTION,
                max_bars=_HOURLY_REFRESH_MAX_BARS,
            )
    except Exception:
        logger.exception("hourly_bar_refresh_failed -- synth will use stale bars")


async def _run_phase2(
    analysis_svc: AnalysisService,
    unanalyzed: list[News],
    tick_id: int,
) -> dict[str, list[ClassifiedNewsItem]]:
    """Phase 2: stage-1 classification per news item.

    Each item runs through `analysis_svc.classify_and_persist`, which writes a
    `news_classifications` row. Stage-2 synthesizer (called below) consumes the
    per-asset groups produced here — signals are no longer written here
    (ADR-0024).

    Returns the in-memory `{asset: [ClassifiedNewsItem, ...]}` map for stage 2.
    """
    classifications_by_asset: dict[str, list[ClassifiedNewsItem]] = {}
    for news_item in unanalyzed:
        progress.set_current(news_item.id, news_item.title, news_item.snippet)
        item_asset: str | None = None
        item_result = "irrelevant"
        classifier_direction: str | None = None
        classifier_confidence: float | None = None
        outcome = None
        try:
            outcome = await analysis_svc.classify_and_persist(
                news_item, tick_id
            )
            if outcome.error is not None:
                item_result = "error"
            classification = outcome.classification
            if (
                classification is not None
                and classification.asset is not None
                and classification.direction is not None
                and classification.confidence is not None
            ):
                item_asset = classification.asset
                classifier_direction = classification.direction
                classifier_confidence = float(classification.confidence)
                item_result = (
                    f"{classification.direction} {classifier_confidence:.2f}"
                )
                classifications_by_asset.setdefault(
                    classification.asset, []
                ).append(
                    ClassifiedNewsItem(
                        news_id=news_item.id,
                        title=news_item.title,
                        snippet=news_item.snippet,
                        direction=classification.direction,
                        confidence=classification.confidence,
                    )
                )
        except Exception:
            # DB failures past the service's retry budget bubble up here
            # (LLM-tier failures are returned as Outcome.fail and don't raise).
            logger.exception(
                "analysis failed for news_id=%d - skipping", news_item.id
            )
            item_result = "error"
        finally:
            filter_outcome = outcome.filter if outcome is not None else None
            progress.finish_item(
                item_result,
                asset=item_asset,
                filter_decision=(
                    filter_outcome.decision if filter_outcome else None
                ),
                filter_model=(
                    filter_outcome.model if filter_outcome else None
                ),
                filter_confidence=(
                    filter_outcome.confidence if filter_outcome else None
                ),
                classifier_direction=classifier_direction,
                classifier_confidence=classifier_confidence,
            )
            progress.increment()
    return classifications_by_asset


def _build_weighted_vote(items: list[ClassifiedNewsItem]) -> str:
    """Human-readable BUY vs SELL summary mirroring the synthesizer prompt
    (analysis/adapters/openai.py::_format_weighted_vote). Kept short for the
    drill-down dialog — full prompt content is not surfaced."""
    buy_w = sum(
        (float(i.confidence) for i in items if i.direction == "BUY"),
        start=0.0,
    )
    sell_w = sum(
        (float(i.confidence) for i in items if i.direction == "SELL"),
        start=0.0,
    )
    buy_n = sum(1 for i in items if i.direction == "BUY")
    sell_n = sum(1 for i in items if i.direction == "SELL")
    return (
        f"BUY {buy_w:.2f} ({buy_n}) vs SELL {sell_w:.2f} ({sell_n})"
    )


async def _run_phase2_synth(
    session: AsyncSession,
    capital_client: CapitalClient,
    analysis_svc: AnalysisService,
    tick_id: int,
    classifications_by_asset: dict[str, list[ClassifiedNewsItem]],
) -> None:
    """Stage-2 fan-out: one synthesizer call per asset with classified news.

    Per-asset try/except — one asset's failure (quote fetch, history, LLM) must
    not block the others (ADR-0024). A failure rolls back the shared session so
    subsequent assets aren't poisoned by a pending transaction.
    """
    progress.set_phase("synthesizing")
    for asset, items in classifications_by_asset.items():
        if not items:
            continue
        try:
            # Asset codes equal Capital.com epics for the three tradeable
            # instruments (see execution.asset_mapping).
            epic = asset
            try:
                quote = await capital_client.get_quote(epic)
            except (CapitalAuthError, CapitalTransportError):
                logger.exception(
                    "phase2_synth_quote_failed",
                    extra={
                        "event_class": "critical_alert",
                        "component": "orchestrator",
                        "asset": asset,
                        "tick_id": tick_id,
                    },
                )
                continue
            bars = await prices_get_history(
                session,
                epic,
                resolution=_SYNTH_BAR_RESOLUTION,
                limit=_SYNTH_BAR_LIMIT,
            )
            closes = [bar.close for bar in bars]
            rsi_val = (
                prices_rsi(closes, _SYNTH_RSI_PERIOD)
                if len(closes) > _SYNTH_RSI_PERIOD
                else None
            )
            sma_val = (
                prices_sma(closes, _SYNTH_SMA_PERIOD)
                if len(closes) >= _SYNTH_SMA_PERIOD
                else None
            )
            synth_outcome = await analysis_svc.synthesize_for_asset(
                tick_id=tick_id,
                asset=asset,
                classified_items=items,
                quote=quote,
                bars=bars,
                rsi=rsi_val,
                sma=sma_val,
            )
            synthesis = synth_outcome.synthesis
            if synthesis is not None and synthesis.direction in ("BUY", "SELL"):
                conf = float(synthesis.confidence or 0)
                news_pack = [
                    SynthNewsRef(
                        news_id=item.news_id,
                        title=item.title,
                        direction=item.direction,
                        confidence=float(item.confidence),
                    )
                    for item in items
                ]
                progress.record_synth_signal(
                    asset,
                    synthesis.direction,
                    conf,
                    signal_id=synthesis.signal_id,
                    rationale=synthesis.rationale,
                    entry_price=(
                        float(synthesis.entry_price_estimate)
                        if synthesis.entry_price_estimate is not None
                        else None
                    ),
                    take_profit_price=(
                        float(synthesis.take_profit_price)
                        if synthesis.take_profit_price is not None
                        else None
                    ),
                    stop_loss_price=(
                        float(synthesis.stop_loss_price)
                        if synthesis.stop_loss_price is not None
                        else None
                    ),
                    news_pack=news_pack,
                    weighted_vote=_build_weighted_vote(items),
                    rsi=float(rsi_val) if rsi_val is not None else None,
                    sma=float(sma_val) if sma_val is not None else None,
                )
        except Exception:
            logger.exception(
                "phase2_synth_failed",
                extra={
                    "event_class": "critical_alert",
                    "component": "orchestrator",
                    "asset": asset,
                    "tick_id": tick_id,
                },
            )
            await session.rollback()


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
                # Check active-trade BEFORE risk: after a successful execute the
                # asset will have an active trade either way, so we can't infer
                # the skip reason from a post-call check.
                had_active = await execution_svc.has_active_trade_for_asset(
                    signal.asset
                )
                intent = await risk_svc.evaluate_and_persist(signal)
                await analysis_svc.mark_signal_processed(session, signal.id)
                if intent is not None:
                    await execution_svc.execute(intent)
                    progress.update_synth_status(signal.id, "executed")
                elif had_active:
                    progress.update_synth_status(signal.id, "skipped_active")
                else:
                    progress.update_synth_status(signal.id, "skipped_other")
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
                progress.update_synth_status(signal.id, "skipped_other")
                # Reset the shared session so the next signal isn't poisoned by
                # a PendingRollbackError from this signal's failed flush.
                await session.rollback()
