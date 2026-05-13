# ADR-0008: `news/` owns the entire vector store (single collection)

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

We use a vector store (Qdrant) for two things:
- **Semantic dedupe of incoming news** — different sources reporting the same event.
- **Retrieval of similar past news** — context for the strong LLM when generating a signal.

Both are about news. The natural questions: should there be one collection or several? Which module owns it?

## Options considered

1. **`news/` owns the entire vector store.** One Qdrant collection: `news_embeddings`. `analysis/` calls `news.find_similar(news_id, k)` when it wants context. `news/` produces embeddings on insert.
2. **Two collections, two owners.** `news/` owns `news_embeddings` for dedupe. `analysis/` owns `signal_embeddings` for "find similar past signal".
3. **Separate `embeddings/` module.** Vector store is a cross-cutting concern. Other modules call `embeddings.upsert / search`. Heavy abstraction, vendor-locked-out at the boundary.

## Decision

**Option 1: `news/` owns the entire vector store, one collection (`news_embeddings`).**

- `news/` embeds every new news item on insert and writes to Qdrant.
- `news/` exposes `find_similar(news_id, k)` in its service API.
- `analysis/` does not touch Qdrant directly. It calls `news.find_similar` when building context for the strong LLM.
- "Similar past signal" retrieval is implemented as "similar past news that produced signals" — joining `news_embeddings` neighbours with the `signals` table.

## Consequences

**Positive**:
- One owner, one collection, one schema. Easy to back up, easy to reason about.
- Cross-module access stays inside the strict service API rule ([`0003-strict-module-api.md`](0003-strict-module-api.md)) — no module imports the Qdrant client except `news/`.
- Embedding cost is paid once per news, regardless of how many modules use the result.

**Negative**:
- "Similar past signal" semantics are coupled to news. If we ever want to embed something else (e.g. signal reasoning text) in a separate vector space, we revisit this.
- `analysis/` cannot tune the embedding model independently of `news/`.

**Mitigation**:
- The embedder choice (model, dimension) is config-driven in `shared/config.py`, so changing it is a single setting + a re-embedding job, not a refactor.

## Process-level vs module-level access

C4 Container diagrams show **process-level** TCP connectivity (e.g. the `web` process opens a TCP connection to Qdrant because the `news/` module runs inside it). This does **not** mean other modules access Qdrant directly. Module-level access remains strictly gated:

- The `news/` module is the **only** module that imports a Qdrant client.
- The `web` process happens to open a TCP socket to Qdrant because `news/` runs inside it as part of the dashboard request path (via `news.list_for_dashboard()` / `news.find_similar()`).
- The `cli` process opens the same kind of socket for the same reason (`news/` runs inside `cli` too, used by the hourly chain).
- Container-diagram edges to `vec` are labelled `via news/` to make this distinction explicit.

If a future module ever needs vector retrieval, it calls `news/`'s service Protocol — never the Qdrant client directly. If a genuinely different vector space is needed (e.g. a non-news embedding), [ADR-0019](0019-shared-clients-for-multi-consumer-externals.md) applies: the Qdrant client moves to `shared/clients/qdrant/` and each consumer module publishes its own Protocol slice.

## What this rules out

- A `signal_embeddings` collection (we synthesise the same retrieval through news).
- Direct Qdrant calls from `analysis/` or `dashboard/`.
- Any container-diagram or component-diagram edge from a non-`news/` module to Qdrant **without** the `via news/` label.

## Related

- [`0003-strict-module-api.md`](0003-strict-module-api.md)
- [`0019-shared-clients-for-multi-consumer-externals.md`](0019-shared-clients-for-multi-consumer-externals.md) — applies if a non-news vector workload ever appears
- [`../architecture/data-model.md`](../architecture/data-model.md)
- [`../architecture/component-diagrams/news.md`](../architecture/component-diagrams/news.md)
- [`../architecture/component-diagrams/analysis.md`](../architecture/component-diagrams/analysis.md)
- [`../architecture/container-diagram.md`](../architecture/container-diagram.md) — edges to `vec` carry the `via news/` label
