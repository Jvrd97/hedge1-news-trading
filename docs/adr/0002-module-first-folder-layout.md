# ADR-0002: Module-first folder layout

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

A modular monolith ([`0001-modular-monolith.md`](0001-modular-monolith.md)) needs a folder layout that physically expresses module boundaries. The default Python web project layout (`src/models/`, `src/services/`, `src/api/`) groups by **technical layer**, not by **domain**, which makes module ownership invisible.

## Options considered

1. **Layer-first** — `src/models/`, `src/services/`, `src/api/`, `src/db/`. Files inside divided by domain. Familiar to anyone coming from Django / standard FastAPI.
2. **Module-first** — `src/<module>/{api,services,models,repo,adapters}.py`. Each module is a self-contained mini-app.
3. **Hybrid** — `src/modules/<name>/` for business modules + `src/shared/` for cross-cutting (db base, logging, config, types, exceptions).

## Decision

**Option 3 (hybrid), expressed as Option 2 with `src/shared/`**:

```
src/
  shared/        # db base, logging, config, types (Asset, Direction, Horizon), exceptions, ratelimit
  news/          # api.py, services/, models.py, repo.py, adapters/
  analysis/
  market/
  risk/
  portfolio/
  execution/
  performance/
  notifier/
  dashboard/
  orchestrator/
  cli/           # Typer commands
  web/           # FastAPI app + ws_listener
alembic/
  versions/
  env.py
tests/
  <mirrors src structure>
```

Each module owns its files. Cross-module imports are limited to:
- `from <other_module>.api import <ServiceProtocol>` — the only public surface.
- `from shared.<x> import ...` — common utilities.

A module is forbidden from importing another module's `models`, `repo`, `services`, or `adapters`. CI grep check enforces this.

## Consequences

**Positive**:
- Walking into the repo, the domain map is immediately visible.
- A module can be extracted to its own package / repo without restructuring.
- Test layout mirrors source layout, so adding a module = adding `src/<x>/` + `tests/<x>/` and nothing else.

**Negative**:
- Newcomers expecting the layer-first convention need to be told.
- Slightly more files initially because each module has its own `models.py`, `repo.py`, etc., even when small.

**Mitigation**:
- A short `src/README.md` will explain the layout.
- The `shared/` directory absorbs the things that genuinely don't belong to one module.

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`0003-strict-module-api.md`](0003-strict-module-api.md)
- [`0007-single-postgres-public-schema.md`](0007-single-postgres-public-schema.md)
