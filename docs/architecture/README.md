# Architecture Documentation

> Last reviewed: 2026-05-13
> Reviewer: @Jvrd97 (single owner)
> Source grillings:
> - [`brain-dumps/architecture/2026-05-13-hedge1-modular-monolith-arch-grill.md`](../../brain-dumps/architecture/2026-05-13-hedge1-modular-monolith-arch-grill.md) — initial design
> - [`brain-dumps/architecture/2026-05-13-shared-resources-arch-grill.md`](../../brain-dumps/architecture/2026-05-13-shared-resources-arch-grill.md) — shared-resource ownership (post-review)

## Read this first

Hedge1 is a single-user, news-driven trading signal system that runs as a **modular monolith** on a local home server with Docker Compose. Every hour it ingests news for a fixed asset universe (BRENT, SPY, QQQ, JETS, XLE, VIX), analyses them with an LLM pipeline, and auto-executes trades on a Capital.com **demo** account. In parallel it builds a forward dataset of (signal → actual price movement at 1h/4h/1d/3d/7d) for every signal it produces.

## Navigation

### High-level (start here)
- [`system-context.md`](system-context.md) — what's inside Hedge1, what's outside (C4 L1)
- [`container-diagram.md`](container-diagram.md) — entrypoints, modules, data stores (C4 L2)

### Deep dives
- [`component-diagrams/`](component-diagrams/) — internals of the heavier modules (C4 L3)
- [`data-flow/`](data-flow/) — sequence diagrams for the key flows (hourly chain, trade close, snapshot collector)
- [`data-model.md`](data-model.md) — table-by-table ownership and access rules

### Decisions and context
- [`../adr/`](../adr/) — every cross-cutting decision (20 ADRs as of 2026-05-13)
- [`cross-cutting.md`](cross-cutting.md) — secrets, observability, migrations, async stack
- [`glossary.md`](glossary.md) — ubiquitous domain terms
- [`risks.md`](risks.md) — risky assumptions register + spike actions

## How to update this

- New module → update [`container-diagram.md`](container-diagram.md) and add a [`component-diagrams/<name>.md`](component-diagrams/) if it has non-trivial internal structure
- New decision affecting 2+ modules → new ADR in [`../adr/`](../adr/)
- New domain term → [`glossary.md`](glossary.md)
- Major redesign → run `/grill-me-arch` first, then update everything

## Status of v1

The architecture is **ready to implement** subject to one validation gate: the Capital.com API spike (see [`risks.md`](risks.md)) must complete before [`adr/0006-websocket-inside-fastapi.md`](../adr/0006-websocket-inside-fastapi.md) and [`adr/0012-client-side-order-idempotency.md`](../adr/0012-client-side-order-idempotency.md) are locked.
