# ADR-0001: Modular monolith over microservices for v1

- **Status**: Accepted
- **Date**: 2026-05-13
- **Deciders**: trader (single owner)

## Context

Hedge1 is a single-user trading-signal system. Eight bounded contexts were identified (news ingestion, news analysis, market data, risk, portfolio, execution, performance tracking, notification, dashboard). The instinct in modern Python backend work is to ship each as a microservice. We have to decide the deployment unit before module shape.

Constraints:
- Single user, single deployment, home-server hosting.
- Hourly cadence — no scaling pressure.
- Solo maintainer.
- Want clean module boundaries to keep the option of splitting later.

## Options considered

1. **Microservices from day 1.** Eight services, gRPC or HTTP between them, each with its own DB schema or DB. Industry default for serious systems.
2. **Modular monolith.** Single Python process / package, modules with strict service-API boundaries (Protocol-based), one DB. Splittable later.
3. **Single flat app.** No module discipline — files organised by layer (`models/`, `services/`, `api/`). Cheapest to start, expensive to refactor.

## Decision

**Option 2: modular monolith.**

- 10 modules under `src/<name>/`, self-contained (`api/`, `services/`, `models/`, `repo/`, `adapters/`).
- Cross-module access only through Protocol-based service APIs ([`0003-strict-module-api.md`](0003-strict-module-api.md)).
- Single deployment unit, but a clean path to extract a module to a microservice.

## Consequences

**Positive**:
- Zero ops overhead from inter-service comms in v1.
- A bug in one module can't take down the orchestrator's DB connection because there isn't one — they share the same pool. This is a feature for a single-user system.
- Module discipline gives us optionality to extract `analysis/` (the LLM cost-heavy module) into its own service if we ever want horizontal scaling. The grilling identified `analysis/` as the natural first split.

**Negative**:
- Module boundaries are policed by code review only ([`0007-single-postgres-public-schema.md`](0007-single-postgres-public-schema.md)). Drift is possible.
- A bug in any module can crash the whole process.
- Resource isolation is impossible — a runaway LLM call ties up the same event loop that the dashboard runs on.

**Mitigations**:
- The web entrypoint and the CLI entrypoint are separate processes ([`0010-two-entrypoints.md`](0010-two-entrypoints.md)) — a hung CLI run does not kill the dashboard.
- Per-step transactions and idempotency ([`0011-per-step-transactions.md`](0011-per-step-transactions.md)) keep partial-failure damage scoped.

## Migration path

If v1 succeeds and load grows:
1. First extract `analysis/` (stateless, cost-heavy) — replace direct calls with HTTP through its existing Protocol.
2. Second candidate: `news/` (I/O heavy, separable storage including Qdrant).
3. Trading core (`risk/` + `portfolio/` + `execution/`) likely stays together longest — they coordinate tightly.

## Related

- [`0002-module-first-folder-layout.md`](0002-module-first-folder-layout.md)
- [`0003-strict-module-api.md`](0003-strict-module-api.md)
- [`0004-direct-function-calls.md`](0004-direct-function-calls.md)
