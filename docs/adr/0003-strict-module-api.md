# ADR-0003: Strict module API via Protocol-based interfaces (no cross-module SQL)

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

In a modular monolith with one shared database, it is technically possible for any module to read any table. If we let that happen, the module boundaries we drew on paper ([`0001-modular-monolith.md`](0001-modular-monolith.md), [`0002-module-first-folder-layout.md`](0002-module-first-folder-layout.md)) evaporate. Every refactor becomes a hunt for SQL that knows about another module's schema.

The dashboard module is the worst-case temptation: it naturally wants to JOIN across all tables to render summary views.

## Options considered

1. **Strict service API** — every cross-module read goes through the owner's `ServiceProtocol`. Nothing else. Even the dashboard.
2. **Strict for write paths, loose for dashboard** — business modules talk through services; the dashboard reads SQL freely.
3. **Convention only** — everyone reads everything, code review polices it.

## Decision

**Option 1: strict service API for everyone, including the dashboard.**

- Each module exposes a `ServiceProtocol` in `src/<module>/api.py`.
- Other modules import the Protocol type and receive a concrete implementation via constructor injection in `src/composition.py`.
- No cross-module SQL. Ever. Not even in the dashboard.

## Consequences

**Positive**:
- Module ownership of data is enforceable. A schema change in `news/` cannot break `dashboard/` silently — the breakage shows up at the Protocol seam.
- Migration to microservices is a straight swap: replace the in-process implementation with an HTTP client behind the same Protocol.
- Tests can stub each module's Protocol cleanly without touching the DB.

**Negative**:
- Boilerplate. The dashboard now has to compose data from N service calls instead of one JOIN. N+1 query risk.
- For some reporting needs (e.g. a wide table joining signals × outcomes × trades), a service-based approach is awkward. We accept this — the dashboard is a single-user view, not a BI tool.

**Mitigations**:
- Each module's service may expose a "rich read" method specifically for the dashboard's needs (e.g. `analysis.list_signals_for_dashboard(since, asset)` returns a DTO with everything the UI needs in one shot).
- If the N+1 cost ever bites, we add `dashboard/`-specific SQL views in `shared/db/views.sql` that **read the same tables** but expose a denormalised contract — and we treat that file as a public contract that every module reviews.

## What this rules out

- No `from execution.repo import TradesRepo` in `performance/`. Use `execution.api.ExecutionService.list_closed_trades()`.
- No `SELECT * FROM signals` from `dashboard/`. Use `analysis.api.AnalysisService.list_signals_for_dashboard()`.
- No SQLAlchemy relationships across module boundaries (no `Trade.signals` relationship if `Trade` lives in `execution/` and `Signal` in `analysis/`).

## Related

- [`0007-single-postgres-public-schema.md`](0007-single-postgres-public-schema.md)
- [`0004-direct-function-calls.md`](0004-direct-function-calls.md)
