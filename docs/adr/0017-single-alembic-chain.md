# ADR-0017: Single Alembic versions chain with `NNNN_<module>_<desc>.py` naming

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

We have one PostgreSQL DB with one schema ([`0007-single-postgres-public-schema.md`](0007-single-postgres-public-schema.md)) and 10 modules that each own some tables ([`../architecture/data-model.md`](../architecture/data-model.md)). Alembic offers two relevant patterns:

- **Single linear migration chain** in one `alembic/versions/` directory.
- **Branched (multi-environment) chain** with per-module heads.

## Options considered

1. **Single linear chain.** Naming convention `NNNN_<module>_<desc>.py` (e.g. `0001_news_init.py`, `0002_analysis_init.py`). All modules share one `Base` from `shared/db/Base`. Alembic autogenerate sees every model in the package.
2. **Per-module branches.** Each module has its own Alembic environment / head. Allows independent versioning per module — the standard pattern when extracting microservices later.
3. **No Alembic.** Use SQL migrations by hand. Rejected — too manual.

## Decision

**Option 1: single linear Alembic chain with module-prefix naming.**

- Models live in `src/<module>/models.py`. Each inherits from `shared.db.Base`.
- `alembic/env.py` imports all module models so `--autogenerate` sees them.
- Migration files are named `alembic/versions/NNNN_<module>_<short_desc>.py` where `NNNN` is the global sequence.
- One migration may touch multiple modules (e.g. adding a foreign key) — this is allowed and not unusual.

## Consequences

**Positive**:
- One linear history. `alembic upgrade head` does everything. Easy to reason about, easy to operate.
- Naming convention surfaces ownership in the file listing.
- `mypy --strict` and IDE autocompletion work because there's one Base, one metadata.

**Negative**:
- We can't roll back one module's schema independently.
- When extracting a module to a microservice, we'll need to fork the migrations: identify the module's tables, replay only those into the new service's DB, then truncate them from the monolith. A manual but bounded operation.

## Migration discipline (per `.claude/CLAUDE.md`)

- An applied migration is **never edited**. If wrong, write a new migration that fixes it.
- Every migration is **reversible** (`downgrade()` implemented and tested manually) — the discipline is in the project rules and applies here.
- `--autogenerate` is a starting point. Always read the generated diff and edit before committing — autogenerate misses index renames, defaults, check constraints.

## File layout

```
alembic/
  versions/
    0001_news_init.py
    0002_analysis_init.py
    0003_market_init.py
    0004_risk_init.py
    0005_execution_init.py
    0006_portfolio_init.py
    0007_performance_init.py
    0008_shared_errors_table.py
    0009_analysis_llm_calls.py
    ...
  env.py
  script.py.mako
alembic.ini
```

## Related

- [`0007-single-postgres-public-schema.md`](0007-single-postgres-public-schema.md)
- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`../architecture/data-model.md`](../architecture/data-model.md)
