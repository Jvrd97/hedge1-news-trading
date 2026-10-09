# [review:need-review] news-themes
# summary: the per-tick analysis cap comes from settings, and the enabled news
# themes (baskets cut to the tradeable set) reach the stage-1 prompts
"""run_hourly_chain — Postgres advisory lock + news ingestion + analysis fan-out.

Advisory lock is session-level (pg_try_advisory_lock) — held on a dedicated
connection (lock_conn) for the duration of the run. Data operations use a
*separate* AsyncSession/connection so they can commit independently.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.analysis.api import (
    AnalysisService,
    ClassifiedNewsItem,
    CostTracker,
    LLMBudgetExceededError,
    Outcome,
    SynthInputs,
    Turn,
    Verdict,
    analysis_service_cm,
    build_theme_prompts,
    filter_unanalyzed_news_ids,
    get_classifier_assets,
    get_instrument_labels,
    get_instrument_terms,
)
from src.execution.api import execution_service_cm
from src.news.api import (
    News,
    fetch_and_store_capi,
    fetch_news_in_window,
    list_enabled_themes,
)
from src.orchestrator import progress, repo
from src.orchestrator.progress import SynthNewsRef
from src.portfolio.api import portfolio_service_cm
from src.prices.api import get_history as prices_get_history
from src.prices.api import prices_service_cm
from src.prices.api import rsi_or_none as prices_rsi_or_none
from src.prices.api import sma_or_none as prices_sma_or_none
from src.risk.api import risk_service_cm
from src.settings import repo as settings_repo
from src.settings.credentials import resolved_settings
from src.settings.defaults import consilium_defaults, risk_defaults
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    CapitalTransportError,
)
from src.shared.config import Settings, get_settings, reveal
from src.shared.db.session import get_engine

logger = logging.getLogger(__name__)

_ADVISORY_LOCK_KEY = 1001
# Phase 3 pulls unprocessed signals in batches; Phase 2 is unbounded (below).
_SIGNAL_BATCH_LIMIT = 50
# The safety cap on a single tick's news window is `news_window_hard_cap`
# (settings): past it we log `truncated_due_to_volume=true` and process only
# the newest items.
# News lookback per tick: every run analyses news published in the trailing
# 6h window `[run.started_at - 6h, run.started_at)`, matching the 6h cron
# cadence. A fixed lookback (rather than `[prev_run, current_run)`) keeps the
# window stable under off-cadence manual runs — frequent "Run now" clicks
# would otherwise collapse the inter-run window to minutes and starve the
# analysis of candidates. Reprocessing of the overlap is prevented by
# `filter_unanalyzed_news_ids` (news without an LLM call), not by the window.
# Deliberately longer than the six-hour cron period: at exactly one period a
# single failed tick — a budget stop, one network error — dropped its news for
# good, because the next window started where the failed one ended.
_NEWS_WINDOW_LOOKBACK = timedelta(hours=9)

# Ceiling on rows read from the window before the analyzed ones are subtracted.
# The working cap (`news_window_hard_cap`) applies to what is left, so an
# already-processed backlog cannot consume the tick's slots; this only stops an
# unbounded read.
_NEWS_WINDOW_READ_CAP = 2000
# Stage-2 synthesizer market-data window per asset.
_SYNTH_BAR_RESOLUTION = "HOUR"
_SYNTH_BAR_LIMIT = 24
_SYNTH_RSI_PERIOD = 14
_SYNTH_SMA_PERIOD = 20
# How many hourly bars to refresh at the start of each chain. Must comfortably
# exceed _SYNTH_SMA_PERIOD so RSI/SMA can compute right after a cold start.
_HOURLY_REFRESH_MAX_BARS = 48


async def run_hourly_chain(engine: AsyncEngine | None = None) -> None:  # noqa: PLR0915 (linear tick driver — extracting helpers would obscure the phase order)
    """Fetch news, then run LLM analysis on unprocessed articles.

    Safe to call concurrently — only one process proceeds past the advisory lock.
    Each successful acquisition writes one `orchestrator_runs` row (running ->
    completed/failed). Updates `orchestrator.progress` so the dashboard can
    render a live bar.
    """
    _engine = engine or get_engine()
    # Resolved, not raw env: a key the operator entered in Settings must reach
    # this tick without a restart. `settings/credentials.py` owns the choice.
    settings = await resolved_settings()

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
                current_run = await repo.get_run(session, tick_id)
                assert current_run is not None  # just-committed row
                window_end = current_run.started_at

                # Phase 1: news ingestion. Failure here must not block phase 2 —
                # we still want to analyse whatever's already in the news table.
                progress.set_phase("fetching_news")
                try:
                    await fetch_and_store_capi(session)
                except Exception:
                    logger.exception("phase1_news_fetch_failed -- continuing to analysis")

                # Phase 2 processes every news item still lacking an LLM call —
                # `news` lists candidates published in the trailing 6h window,
                # `analysis` filters out the analyzed ones (cross-module join
                # composed here, not in SQL — ADR-0003). Window is the fixed
                # lookback `[run.started_at - 6h, run.started_at)`; the
                # unanalyzed filter (not the window) prevents reprocessing the
                # overlap between adjacent ticks.
                window_start = window_end - _NEWS_WINDOW_LOOKBACK
                # The cap belongs AFTER the analyzed items are removed. Applied
                # in SQL it capped the window itself, so 200 slots filled with
                # articles previous ticks had already processed: run #11 read
                # 200 rows and found 40 worth analysing, and whatever fell off
                # the end was never seen again.
                news_list = await fetch_news_in_window(
                    session,
                    window_start,
                    window_end,
                    limit=_NEWS_WINDOW_READ_CAP,
                )
                unanalyzed_ids = await filter_unanalyzed_news_ids(
                    session, [n.id for n in news_list]
                )
                unanalyzed = [n for n in news_list if n.id in unanalyzed_ids]
                hard_cap = settings.news_window_hard_cap
                dropped = max(0, len(unanalyzed) - hard_cap)
                if dropped:
                    # Newest-first ordering is kept: spending the tick on the
                    # freshest news beats draining the oldest tail.
                    logger.warning(
                        "news_window_truncated",
                        extra={
                            "tick_id": tick_id,
                            "window_start": window_start.isoformat(),
                            "window_end": window_end.isoformat(),
                            "hard_cap": hard_cap,
                            "in_window": len(news_list),
                            "unanalyzed": len(unanalyzed),
                            "dropped": dropped,
                            "truncated_due_to_volume": True,
                        },
                    )
                    unanalyzed = unanalyzed[:hard_cap]
                # Snapshot the live tradeable-epics set once per tick. Used
                # both by the classifier prompt and by the UI to render
                # asset columns dynamically.
                classifier_assets = await get_classifier_assets(session)
                # Prompt-only decoration: the classifier/filter/consilium see
                # "BTTUSD (BitTorrent, CRYPTOCURRENCIES)" instead of a code
                # they can mistake for Bitcoin (run11 audit).
                instrument_labels = await get_instrument_labels(session)
                # Same rows, read as a term dictionary: lets the analysis
                # service log a classification whose epic is named nowhere
                # in the article (run11-05).
                instrument_terms = await get_instrument_terms(session)
                # Sector/macro shocks that name no instrument: each basket is
                # cut to the tradeable set so the classifier is never pointed
                # at an epic its schema enum would reject.
                theme_prompts = build_theme_prompts(
                    await list_enabled_themes(session), classifier_assets
                )
                progress.set_classifier_assets(list(classifier_assets))
                progress.set_phase("analyzing")
                progress.set_total(len(unanalyzed))

                # Sessionmaker bound to the chain's engine — passed to
                # `analysis_service_cm` so each per-unit coroutine inside
                # the analysis service owns its own session (slice 1).
                analysis_sessionmaker = async_sessionmaker(
                    bind=_engine, expire_on_commit=False, autoflush=False
                )
                # Seat models/effort come from the DB so the settings UI takes
                # effect on the next tick; env still supplies the seed values.
                consilium = await settings_repo.load(
                    session, defaults=consilium_defaults(settings)
                )
                async with analysis_service_cm(
                    analysis_sessionmaker,
                    http,
                    filter_threshold=settings.filter_relevance_threshold,
                    daily_budget_usd=Decimal(str(settings.daily_llm_budget_usd)),
                    openai_api_key=reveal(settings.openai_api_key),
                    openrouter_api_key=reveal(settings.openrouter_api_key),
                    consilium_provider=settings.consilium_provider,
                    claude_cli_binary=settings.claude_cli_binary,
                    filter_provider=settings.filter_provider,
                    codex_cli_binary=settings.codex_cli_binary,
                    consilium=consilium,
                    veto_threshold=settings.consilium_veto_threshold,
                    classifier_assets=classifier_assets,
                    instrument_labels=instrument_labels,
                    instrument_terms=instrument_terms,
                ) as analysis_svc:
                    analysis_svc.set_themes(theme_prompts)
                    # ADR-0015 daily LLM cost cap: pre-load today's spent
                    # total, then thread the tracker through both waves so
                    # every paid OpenAI call performs check_and_reserve()
                    # inside the openai_semaphore. Stateless across ticks
                    # (slice 4 of analysis-async-parallelization).
                    cost_tracker = await CostTracker.from_db(
                        session,
                        budget_usd=Decimal(str(settings.daily_llm_budget_usd)),
                    )
                    classifications_by_asset = await _run_phase2(
                        analysis_svc, unanalyzed, tick_id, cost_tracker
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
                                cost_tracker,
                            )
                            await _run_phase3(
                                session, capital_client, analysis_svc, settings
                            )

                await repo.mark_completed(session, tick_id)
            progress.finish()
        except LLMBudgetExceededError as exc:
            # ADR-0015 kill switch fired mid-tick. Already-committed rows
            # (classifications / syntheses written before the raise) remain
            # in DB by design — the PRD calls this "tick fails partially".
            # Fire one structured critical alert (ADR-0016) and re-raise so
            # the run is stamped failed.
            logger.exception(
                "analysis_cost_cap_exceeded",
                extra={
                    "event_class": "critical_alert",
                    "component": "orchestrator",
                    "function": "cost_tracker",
                    "spent_usd": str(exc.spent_usd),
                    "budget_usd": str(exc.budget_usd),
                },
            )
            progress.fail(str(exc))
            if tick_id is not None:
                async with AsyncSession(_engine, expire_on_commit=False) as fs:
                    try:
                        await repo.mark_failed(fs, tick_id, str(exc))
                    except Exception:
                        logger.exception("orchestrator_run_mark_failed_failed")
            raise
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
    cost_tracker: CostTracker,
) -> dict[str, list[ClassifiedNewsItem]]:
    """Phase 2: stage-1 classification, parallel wave (slice 2).

    Delegates the per-news fan-out to
    `analysis_svc.run_filter_and_classify_wave`, threading in observer
    callbacks so the UI progress counters / per-item feed stay live as the
    coroutines complete.

    Returns the in-memory `{asset: [ClassifiedNewsItem, ...]}` map for stage 2.
    """

    def _on_start(news: News) -> None:
        progress.wave1_start_item()

    def _on_complete(news: News, outcome: Outcome) -> None:
        failed = outcome.error is not None
        item_result: str = "error" if failed else "irrelevant"
        asset: str | None = None
        classifier_direction: str | None = None
        classifier_confidence: float | None = None
        c = outcome.classification
        if (
            c is not None
            and c.asset is not None
            and c.direction is not None
            and c.confidence is not None
        ):
            asset = c.asset
            classifier_direction = c.direction
            classifier_confidence = float(c.confidence)
            item_result = f"{c.direction} {classifier_confidence:.2f}"
        f = outcome.filter
        progress.wave1_record_item(
            news.id,
            news.title,
            news.snippet,
            item_result,
            failed=failed,
            asset=asset,
            filter_decision=f.decision if f else None,
            filter_model=f.model if f else None,
            filter_confidence=f.confidence if f else None,
            classifier_direction=classifier_direction,
            classifier_confidence=classifier_confidence,
        )
        # `done` is the legacy "items completed" counter the stepper still
        # uses for its 34/50 bar — keep it in sync with the wave counters.
        progress.increment()

    return await analysis_svc.run_filter_and_classify_wave(
        unanalyzed,
        tick_id,
        cost_tracker=cost_tracker,
        on_start=_on_start,
        on_complete=_on_complete,
    )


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
    cost_tracker: CostTracker,
) -> None:
    """Stage-2 fan-out: one synth coroutine per asset, gathered.

    Slice 3 of analysis-async-parallelization: replaces the sequential per-
    asset loop with a single `analysis_svc.run_synth_wave(...)` that owns the
    `asyncio.gather`. Each coroutine internally runs
    quote -> bars -> synth -> persist sequentially so the quote stays fresh
    against its synth. Per-asset failures surface in-band via
    `Outcome.fail(...)` (or as a None `prepare_inputs` result on broker
    failure) so one asset's failure does not poison the others (ADR-0024).
    """
    progress.set_phase("synthesizing")
    settings = get_settings()
    if not any(items for items in classifications_by_asset.values()):
        return

    async def _prepare_inputs(asset: str) -> SynthInputs | None:
        # Asset codes equal Capital.com epics for the tradeable instruments
        # (see execution.asset_mapping).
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
            return None
        bars = await prices_get_history(
            session,
            epic,
            resolution=_SYNTH_BAR_RESOLUTION,
            limit=_SYNTH_BAR_LIMIT,
        )
        closes = [bar.close for bar in bars]
        # `*_or_none` also rejects degenerate windows (zeroed or flat closes):
        # the raw formulas answer 50/0 there, which the prompt cannot tell apart
        # from a real neutral reading. `None` renders as `n/a` instead.
        rsi_val = prices_rsi_or_none(closes, _SYNTH_RSI_PERIOD)
        sma_val = prices_sma_or_none(closes, _SYNTH_SMA_PERIOD)
        # A round trip that costs more than the thesis can earn makes the whole
        # deliberation pointless: run #11 spent nineteen CLI calls on BTTUSD at
        # a ~5% spread before three agents independently rediscovered the fact.
        spread = quote.spread_pct()
        if spread > Decimal(str(settings.max_spread_pct)):
            logger.info(
                "synth_skipped_wide_spread asset=%s spread_pct=%.4f max=%.4f",
                asset,
                float(spread),
                settings.max_spread_pct,
            )
            return None
        return SynthInputs(quote=quote, bars=bars, rsi=rsi_val, sma=sma_val)

    def _on_start(asset: str) -> None:
        progress.wave2_start(asset)

    def _on_turn(asset: str, turn: Turn) -> None:
        progress.consilium_turn_recorded(
            asset,
            turn_idx=turn.turn_idx,
            agent=turn.agent,
            role=turn.role,
            content=turn.content,
            model=turn.model,
        )

    def _on_verdict(asset: str, verdict: Verdict) -> None:
        progress.consilium_verdict_recorded(
            asset,
            agent=verdict.agent,
            direction=verdict.direction,
            confidence=(
                float(verdict.confidence) if verdict.confidence is not None else None
            ),
            has_veto=verdict.has_veto,
        )

    # One line per tick answering "why no signal": which assets entered the
    # wave and how each ended. Previously every rejection logged separately
    # and nothing tied them together.
    outcomes: dict[str, str] = {}

    def _on_complete(
        asset: str, outcome: Outcome, inputs: SynthInputs | None
    ) -> None:
        progress.wave2_finish(asset)
        outcomes[asset] = (
            outcome.error
            if outcome.error is not None
            else (outcome.synthesis.direction if outcome.synthesis else "no_synthesis")
        )
        if outcome.error is not None:
            logger.warning(
                "phase2_synth_outcome_error asset=%s tick_id=%d error=%s",
                asset,
                tick_id,
                outcome.error,
            )
            return
        synthesis = outcome.synthesis
        if synthesis is None:
            return
        # A NONE verdict is still a result worth showing: the consilium spent
        # minutes reaching it. It is recorded with direction=None and never
        # reaches Phase 3.
        traded = synthesis.direction in ("BUY", "SELL")
        items = classifications_by_asset[asset]
        rsi_val = inputs.rsi if inputs is not None else None
        sma_val = inputs.sma if inputs is not None else None
        conf = float(synthesis.confidence) if synthesis.confidence is not None else None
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
            synthesis.direction if traded else None,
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

    await analysis_svc.run_synth_wave(
        tick_id=tick_id,
        classifications_by_asset=classifications_by_asset,
        prepare_inputs=_prepare_inputs,
        cost_tracker=cost_tracker,
        on_start=_on_start,
        on_complete=_on_complete,
        on_turn=_on_turn,
        on_verdict=_on_verdict,
    )
    considered = [a for a, items in classifications_by_asset.items() if items]
    logger.info(
        "phase2_synth_summary tick_id=%d considered=%d outcomes=%s skipped=%s",
        tick_id,
        len(considered),
        # e.g. {'GOLD': 'BUY', 'TSLA': 'NONE'}
        outcomes or "{}",
        [a for a in considered if a not in outcomes] or "none",
    )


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
    # Read per tick, like the consilium seats: an edit on the dashboard sizes
    # the next trade without a restart. Env only seeds the row.
    risk_config = await settings_repo.load_risk(
        session, defaults=risk_defaults(settings)
    )
    async with (
        portfolio_service_cm(session, capital_client) as portfolio_svc,
        execution_service_cm(session, capital_client) as execution_svc,
        risk_service_cm(
            session,
            portfolio=portfolio_svc,
            execution=execution_svc,
            capital_client=capital_client,
            max_position_pct=risk_config.position_pct,
            max_spread_pct=Decimal(str(settings.max_spread_pct)),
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
