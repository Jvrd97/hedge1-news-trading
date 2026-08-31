# [review:need-review] selfreview-03
# summary: story deduplication measured — eight retellings of one event inside
# the window collapse into one story, and the window is a named constant.
"""Integration: `reports.metrics` duplicate stories over seeded articles.

Ingestion deduplicates on `news.url_hash` alone, so eight outlets retelling
one 13F filing enter the pipeline as eight independent facts and the consilium
reads them as eight confirmations. This group measures that gap: how many
articles arrived against how many distinguishable stories they amount to.

The rule is deliberately narrow — same source, same classified asset, published
inside `DUPLICATE_WINDOW`. An article the classifier tied to no asset is never
folded into anything: the metric understates the problem rather than inventing
duplicates that are not there.

Nothing here fixes the deduplication; measuring it is the whole job.

What these lock down:
  * eight retellings inside the window are one story
  * the window is a named constant, so widening it is a code change
  * a different source, a different asset, or a wider gap keeps them apart
  * an article with no asset stands alone
  * an empty period answers with zeros rather than raising
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import (
    DUPLICATE_WINDOW,
    MAX_DUPLICATE_CLUSTERS,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import insert_classification, insert_news

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=8)

RETELLINGS = 8


async def _metrics(engine: AsyncEngine, start: datetime, end: datetime) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(session, period_start=start, period_end=end)


async def _seed_article(
    engine: AsyncEngine,
    *,
    key: str,
    source: str,
    asset: str | None,
    published_at: datetime,
    fetched_at: datetime = INSIDE,
) -> None:
    async with engine.begin() as conn:
        news_id = await insert_news(
            conn,
            key=key,
            fetched_at=fetched_at,
            source=source,
            published_at=published_at,
        )
        await insert_classification(
            conn, news_id=news_id, created_at=fetched_at, asset=asset
        )


async def test_eight_retellings_inside_the_window_are_one_story(
    reports_engine: AsyncEngine,
) -> None:
    """The 13F case: one filing, eight articles, one fact."""
    for index in range(RETELLINGS):
        await _seed_article(
            reports_engine,
            key=f"13f{index}",
            source="reuters",
            asset="US500",
            published_at=INSIDE + timedelta(seconds=index * 5),
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.news == RETELLINGS
    assert metrics.duplicates.stories == 1
    assert metrics.duplicates.duplicates == RETELLINGS - 1
    assert metrics.duplicates.duplicate_pct == 87.5


async def test_the_window_is_a_named_constant(reports_engine: AsyncEngine) -> None:
    """Two articles one tick past the window are two stories, not one."""
    await _seed_article(
        reports_engine, key="near", source="reuters", asset="US500", published_at=INSIDE
    )
    await _seed_article(
        reports_engine,
        key="far",
        source="reuters",
        asset="US500",
        published_at=INSIDE + DUPLICATE_WINDOW + timedelta(seconds=1),
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.stories == 2
    assert metrics.duplicates.duplicates == 0
    assert metrics.duplicates.window_minutes == DUPLICATE_WINDOW.total_seconds() / 60


async def test_a_different_source_is_a_different_story(reports_engine: AsyncEngine) -> None:
    for source in ("reuters", "bloomberg"):
        await _seed_article(
            reports_engine,
            key=f"src-{source}",
            source=source,
            asset="US500",
            published_at=INSIDE,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.stories == 2


async def test_a_different_asset_is_a_different_story(reports_engine: AsyncEngine) -> None:
    for asset in ("US500", "GOLD"):
        await _seed_article(
            reports_engine,
            key=f"asset-{asset}",
            source="reuters",
            asset=asset,
            published_at=INSIDE,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.stories == 2


async def test_an_article_without_an_asset_stands_alone(reports_engine: AsyncEngine) -> None:
    """No asset, no claim of duplication — the metric never overstates."""
    for index in range(3):
        await _seed_article(
            reports_engine,
            key=f"noasset{index}",
            source="reuters",
            asset=None,
            published_at=INSIDE,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.news == 3
    assert metrics.duplicates.stories == 3
    assert metrics.duplicates.clusters == ()


async def test_a_cluster_names_its_source_asset_and_size(reports_engine: AsyncEngine) -> None:
    for index in range(3):
        await _seed_article(
            reports_engine,
            key=f"cluster{index}",
            source="bloomberg",
            asset="GOLD",
            published_at=INSIDE + timedelta(minutes=index),
        )
    await _seed_article(
        reports_engine, key="lonely", source="reuters", asset="US500", published_at=INSIDE
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    # Only groups that actually collapsed are worth listing.
    (cluster,) = metrics.duplicates.clusters
    assert cluster.source == "bloomberg"
    assert cluster.asset == "GOLD"
    assert cluster.size == 3
    assert cluster.first_published_at == INSIDE


async def test_cluster_list_is_capped_and_says_so(reports_engine: AsyncEngine) -> None:
    for group in range(MAX_DUPLICATE_CLUSTERS + 2):
        for index in range(2):
            await _seed_article(
                reports_engine,
                key=f"cap{group}-{index}",
                source=f"outlet{group}",
                asset="US500",
                published_at=INSIDE,
            )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.duplicates == MAX_DUPLICATE_CLUSTERS + 2
    assert len(metrics.duplicates.clusters) == MAX_DUPLICATE_CLUSTERS
    assert metrics.duplicates.truncated is True


async def test_articles_are_cut_by_the_fetch_time(reports_engine: AsyncEngine) -> None:
    """An article belongs to the period it was fetched in (ADR-0026)."""
    await _seed_article(
        reports_engine,
        key="fetched-later",
        source="reuters",
        asset="US500",
        published_at=INSIDE,
        fetched_at=PERIOD_END,
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.news == 0


async def test_empty_period_gives_zeros_and_no_share(reports_engine: AsyncEngine) -> None:
    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.duplicates.news == 0
    assert metrics.duplicates.stories == 0
    assert metrics.duplicates.duplicates == 0
    # A share of nothing is not a number.
    assert metrics.duplicates.duplicate_pct is None


async def test_two_runs_over_unchanged_rows_agree(reports_engine: AsyncEngine) -> None:
    for index in range(RETELLINGS):
        await _seed_article(
            reports_engine,
            key=f"det{index}",
            source="reuters",
            asset="US500",
            published_at=INSIDE + timedelta(seconds=index),
        )

    first = await _metrics(reports_engine, PERIOD_START, PERIOD_END)
    second = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert first.duplicates == second.duplicates
    assert first.as_dict() == second.as_dict()
