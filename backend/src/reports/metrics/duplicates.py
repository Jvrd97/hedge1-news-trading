# [review:need-review] selfreview-04
# summary: articles against distinguishable stories — same source, same asset,
# inside one window folded into one cluster.
"""How many of the period's articles were retellings of each other.

Ingestion deduplicates on `news.url_hash` alone, so eight outlets retelling
one filing enter as eight independent facts and the consilium reads them as
eight confirmations. This group measures the gap between articles and
distinguishable stories. It measures only: fixing the deduplication is a
separate ticket.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import NewsClassification
from src.news.models import News
from src.reports.metrics.common import share

# Two articles from the same source about the same asset published inside this
# window are treated as one story. Widening the definition of "the same event"
# is a change to this constant, never a number edited into a query.
DUPLICATE_WINDOW = timedelta(minutes=30)

MAX_DUPLICATE_CLUSTERS = 20

# The window is stored in minutes: the UI states the rule, and a reader should
# not have to divide seconds to learn what "close in time" meant.
_SECONDS_PER_MINUTE = 60


@dataclass(frozen=True, slots=True)
class DuplicateCluster:
    """Articles the period treated as separate facts about one event."""

    source: str
    asset: str
    size: int
    first_published_at: datetime
    last_published_at: datetime
    sample_title: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "asset": self.asset,
            "size": self.size,
            "first_published_at": self.first_published_at.isoformat(),
            "last_published_at": self.last_published_at.isoformat(),
            "sample_title": self.sample_title,
        }


@dataclass(frozen=True, slots=True)
class Duplicates:
    """Articles against distinguishable stories.

    `stories` counts every cluster plus every article that stands alone, so it
    never exceeds `news` and `duplicates` is exactly the difference. An article
    the classifier tied to no asset is always its own story: with no asset
    there is nothing to claim it duplicates, and the metric understates the
    problem rather than inventing one.
    """

    window_minutes: float
    news: int
    stories: int
    duplicates: int
    duplicate_pct: float | None
    clusters: tuple[DuplicateCluster, ...]
    truncated: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "window_minutes": self.window_minutes,
            "news": self.news,
            "stories": self.stories,
            "duplicates": self.duplicates,
            "duplicate_pct": self.duplicate_pct,
            "clusters": [cluster.as_dict() for cluster in self.clusters],
            "truncated": self.truncated,
        }


async def collect_duplicates(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Duplicates:
    """Fold the period's articles into stories and report the difference.

    The folding happens here rather than in SQL for one reason: the threshold
    has to be a constant this module owns, not a number written into a query.
    Articles are ordered by publication time in the database, so each group is
    walked once and every article is measured against the article that opened
    its cluster — never against its predecessor, which would let a slow drip
    of retellings chain into one arbitrarily long story.
    """
    rows = await session.execute(
        select(
            News.id,
            News.source,
            News.published_at,
            News.title,
            NewsClassification.asset,
        )
        .select_from(News)
        .outerjoin(NewsClassification, NewsClassification.news_id == News.id)
        .where(News.fetched_at >= period_start, News.fetched_at < period_end)
        .order_by(News.published_at.asc(), News.id.asc())
    )

    grouped: dict[tuple[str, str], list[tuple[datetime, str]]] = {}
    news_total = 0
    stories = 0
    for _news_id, source, published_at, title, asset in rows:
        news_total += 1
        if asset is None:
            # No asset, no claim of duplication.
            stories += 1
            continue
        grouped.setdefault((str(source), str(asset)), []).append((published_at, str(title)))

    clusters: list[DuplicateCluster] = []
    for (source, asset), articles in grouped.items():
        for cluster in _cluster_by_window(articles):
            stories += 1
            if len(cluster) < 2:
                continue
            clusters.append(
                DuplicateCluster(
                    source=source,
                    asset=asset,
                    size=len(cluster),
                    first_published_at=cluster[0][0],
                    last_published_at=cluster[-1][0],
                    sample_title=cluster[0][1],
                )
            )

    clusters.sort(
        key=lambda entry: (-entry.size, entry.first_published_at, entry.source, entry.asset)
    )
    duplicates = news_total - stories
    return Duplicates(
        window_minutes=DUPLICATE_WINDOW.total_seconds() / _SECONDS_PER_MINUTE,
        news=news_total,
        stories=stories,
        duplicates=duplicates,
        duplicate_pct=share(duplicates, news_total or None),
        clusters=tuple(clusters[:MAX_DUPLICATE_CLUSTERS]),
        truncated=len(clusters) > MAX_DUPLICATE_CLUSTERS,
    )


def _cluster_by_window(
    articles: list[tuple[datetime, str]],
) -> list[list[tuple[datetime, str]]]:
    """Split one (source, asset) group into clusters of `DUPLICATE_WINDOW`."""
    clusters: list[list[tuple[datetime, str]]] = []
    for article in articles:
        if clusters and article[0] - clusters[-1][0][0] <= DUPLICATE_WINDOW:
            clusters[-1].append(article)
        else:
            clusters.append([article])
    return clusters
