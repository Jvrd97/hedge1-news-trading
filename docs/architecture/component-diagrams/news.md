# Component: `news/`

> C4 Level 3: internals of the news ingestion module.
> See [`../container-diagram.md`](../container-diagram.md) for the module roster.

## Responsibility

`news/` is the only writer to `news`, `source_watermarks`, and the `news_embeddings` Qdrant collection ([`../../adr/0008-news-owns-vector-store.md`](../../adr/0008-news-owns-vector-store.md)). It exposes a small Protocol-based service API for `analysis/` (read recent + find similar) and for `dashboard/` (browse).

## Diagram

```mermaid
C4Component
    title news/ — internal components

    Container_Boundary(news, "news/") {
        Component(svc, "NewsService", "Public Protocol API: fetch_recent, find_similar, list_for_dashboard")
        Component(fetcher, "FetchOrchestrator", "Pulls each adapter with its watermark, in parallel")
        Component(extractor, "FullTextExtractor", "newspaper3k / trafilatura / readability — full body extraction when sources only give snippets")
        Component(dedupe, "Deduplicator", "URL hash (fast) + semantic similarity via embeddings (slow)")
        Component(embedder, "Embedder", "Sentence-transformer or remote embeddings; writes to Qdrant")
        Component(repo, "NewsRepo", "asyncpg writes to news + source_watermarks")
        Component(adapters, "Source Adapters", "GdeltAdapter, NewsApiAdapter, FinnhubAdapter, ... — each with own rate limiter")
    }

    ContainerDb_Ext(pg, "PostgreSQL", "news, source_watermarks")
    ContainerDb_Ext(qdrant, "Qdrant", "news_embeddings")
    System_Ext(news_apis, "News APIs")

    Rel(svc, fetcher, "fetch_recent()")
    Rel(fetcher, adapters, "asyncio.gather over enabled adapters")
    Rel(adapters, news_apis, "GET with published_after = watermark")
    Rel(fetcher, extractor, "for each result missing full text")
    Rel(fetcher, dedupe, "for each candidate")
    Rel(dedupe, repo, "lookup by content_hash (URL-derived)")
    Rel(dedupe, embedder, "if URL-unique: compute embedding, query Qdrant for similar")
    Rel(embedder, qdrant, "upsert embedding + payload")
    Rel(fetcher, repo, "INSERT news (UNIQUE on content_hash)")
    Rel(fetcher, repo, "UPDATE source_watermarks per source on success")
    Rel(svc, qdrant, "find_similar: query by news_id embedding")
    Rel(svc, repo, "list_for_dashboard")
```

## Key contracts

```python
# src/news/api.py — the Protocol that other modules see
class NewsService(Protocol):
    async def fetch_recent(self) -> list[NewsItem]:
        """Pull from all enabled sources using their per-source watermarks.
        Idempotent: re-running yields zero duplicates."""

    async def find_similar(self, news_id: UUID, k: int = 5) -> list[NewsItem]:
        """Semantic neighbours from the embeddings collection.
        Used by analysis/ for context retrieval."""

    async def list_for_dashboard(
        self, since: datetime, asset: Asset | None
    ) -> list[NewsItem]:
        """Read-only feed for the trader UI."""
```

## Dedup strategy

Two-tier:

1. **URL-level (fast)** — `content_hash = sha256(canonical_url)`. `UNIQUE(content_hash)` on `news`. Conflict = drop, increment `dedupe_url_hits` log counter.
2. **Semantic (slow, only for URL-unique items)** — embed the title+lead with the configured embedder; query Qdrant for cosine ≥ threshold. If hit → drop, log `dedupe_semantic_hits`. If miss → insert news + upsert embedding.

Threshold tuning is config (`NEWS_DEDUPE_THRESHOLD`, default 0.92). Lower = more aggressive dedup.

## Source adapters

Each adapter lives in `src/news/adapters/<source>.py` and implements:

```python
class SourceAdapter(Protocol):
    name: str  # used as foreign key in source_watermarks
    async def pull(self, since: datetime) -> AsyncIterator[RawNews]:
        ...
```

Each owns its own:
- API key (from `Settings`)
- Token-bucket rate limiter (`shared/ratelimit.py`)
- Circuit breaker on sustained failures
- Watermark advancement: only update `source_watermarks` after a successful, fully consumed pull

Enabled set is config-driven (`ENABLED_NEWS_SOURCES`). Adding a new source = new adapter file + add to settings; no other module changes.

## What `news/` does NOT do

- It does **not** filter by relevance (that's `analysis/` with Qwen).
- It does **not** know about assets at fetch time. Per-asset relevance scores are stored in `analysis/`'s domain (`signals.qwen_relevance_score` per (news, asset)).
- It does **not** call any LLM directly except the embedder (and even that is configurable to a local model).
- It does **not** delete news. The dataset is forever.
