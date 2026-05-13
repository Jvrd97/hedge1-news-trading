# ADR-0007: Single PostgreSQL DB, public schema, ownership through code review

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

The modular monolith ([`0001-modular-monolith.md`](0001-modular-monolith.md)) has 10 modules. Each owns specific tables ([`../architecture/data-model.md`](../architecture/data-model.md)). We need to choose a DB topology that expresses ownership at some level.

Postgres offers three obvious levels:
1. One DB, one `public` schema, all tables together.
2. One DB, multiple schemas (one per module).
3. Multiple DBs (one per module).

## Options considered

1. **Single DB, single `public` schema.** All tables in one bucket. Ownership policed by code review and the strict module API ([`0003-strict-module-api.md`](0003-strict-module-api.md)).
2. **Single DB, schema per module.** `news.news`, `analysis.signals`, `risk.trade_intents`, etc. Cross-schema reads possible but visually flagged. Schema-level grants would enforce write boundaries if we set Postgres roles per module — we don't, but we could.
3. **DB per module.** Hardest separation. Cross-module reads require connection pools to other DBs.

## Decision

**Option 1: single DB, single `public` schema, all tables together.**

- All tables created in `public` by default.
- Ownership lives in two places: the [`../architecture/data-model.md`](../architecture/data-model.md) ownership table, and the strict module API rule ([`0003-strict-module-api.md`](0003-strict-module-api.md)).
- We don't use Postgres roles per module; the application is a single user.

## Consequences

**Positive**:
- Simplest possible DB ops. One connection pool, one Alembic chain ([`0017-single-alembic-chain.md`](0017-single-alembic-chain.md)), one `pg_dump`.
- Cross-module read queries (only via service APIs) hit one connection pool — no FDW or cross-DB joins.
- Migrations are linear and trivial to operate.

**Negative**:
- DB-level enforcement of module boundaries does not exist. A rogue `SELECT` from the wrong module is technically possible — only code review catches it.
- If we ever need to split DBs (per-module backup policy, per-module replication), this is a meaningful refactor.

**Mitigation**:
- The strict module API rule ([`0003-strict-module-api.md`](0003-strict-module-api.md)) and a CI grep that flags cross-module imports of `repo` / `models` / `services` files do most of the policing.
- Table naming convention is `<no prefix>` for v1. If we later want visual separation without changing rows, we can rename tables to `<module>_<table>` — Alembic-friendly, application requires only model `__tablename__` updates.

## When this might flip

- If we ever need different backup cadences per module (e.g. `analysis.llm_calls` is hot append-only, doesn't need point-in-time recovery while `trades` does), schema or DB separation becomes useful.
- If a microservice extraction happens ([`0001-modular-monolith.md`](0001-modular-monolith.md) migration path), the extracted module gets its own DB.

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`0003-strict-module-api.md`](0003-strict-module-api.md)
- [`0017-single-alembic-chain.md`](0017-single-alembic-chain.md)
