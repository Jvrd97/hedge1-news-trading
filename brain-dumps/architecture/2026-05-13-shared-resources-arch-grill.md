# Architecture Grilling: Shared-Resource Ownership Policy — 2026-05-13

> Follow-up to `_review-2026-05-13.md` (FAIL: 2 critical, 7 warnings).
> Resolves 4 of 8 high-severity findings (B1–B4). Doc-drift findings (warnings #4–#8) deferred to a mechanical pass.

## Domain context

Hedge1 modular monolith (see [`2026-05-13-hedge1-modular-monolith-arch-grill.md`](2026-05-13-hedge1-modular-monolith-arch-grill.md) for the system-level grilling).

Architecture review surfaced one common root cause behind 4 critical/warning findings: **no explicit policy for "what happens when 2+ modules legitimately need to talk to the same external/store"**. The current single-axis "ownership" concept (Option 1 — fused: writer = adapter = Protocol) cannot express the Capital.com REST case (3 consumers) or the `errors` table (write-mostly, no business module has natural authority).

This session resolves that gap, applies the resulting policy to all 4 findings, and produces ADR pre-decisions.

## Bounded contexts (unchanged)

10 modules + `shared/`. See [`container-diagram.md`](../../docs/architecture/container-diagram.md). No new contexts introduced.

## Ownership policy (the decision)

### 1. WRITER-OWNERSHIP (for DB tables and vector stores)

**Option 1 — fused.** Exactly one module writes to a table. Cross-module reads only via the owner's Protocol. ADR-0003 remains in force.

### 2. ADAPTER-OWNERSHIP (for external SDK/HTTP clients) — bifurcated

- **2a. Single-consumer external** → adapter is bundled inside the consumer module (Option 1 for adapters).
  - Current instances: Qdrant in `news/`, Qwen in `analysis/`, Strong LLM in `analysis/`, news source clients (GDELT/NewsAPI/Finnhub/EODHD) in `news/`, Telegram Bot in `notifier/`, Capital.com WebSocket in `web/`.

- **2b. Multi-consumer external** → low-level client lives in `shared/clients/<name>/` and is imported by each consumer module. Each consumer module publishes its **own** Protocol slice for its operations. (Option 2 for adapters.)
  - Current instances: **Capital.com REST** only.
  - Low-level client = auth, retries, rate-limit, raw HTTP, typed exceptions, DTOs. NO business logic, NO tables.

### 3. ERRORS

Not a table. Structured JSON logs to stdout (ADR-0016 logs-only, made total). Critical errors trigger `notifier.alert(...)` as a direct module call from the error site. `errors` table is removed from the schema.

## Services proposed (per-finding application)

### B1 — errors writer ambiguity (critical #1)

| Item | Action |
|---|---|
| `errors` table in schema | **Remove** |
| `data-model.md:28` row | Delete |
| `container-diagram.md:19` ContainerDb description | Drop `errors` from PG table list |
| `cross-cutting.md` | Add subsection: "Errors → structured JSON to stdout. Critical errors trigger direct `notifier.alert(...)` from the call site. No DB persistence in v1." |
| `notifier/` API | Stays. Add explicit `notifier.alert(level, module, function, exc, context)` method to public Protocol if not already present |

### B2 — web → vec edge (critical #2)

| Item | Action |
|---|---|
| `container-diagram.md:38` | Relabel: `Rel(web, vec, "via news/ module (R-only for dashboard)")` |
| `container-diagram.md:37` (web → pg) | Same pattern: `Rel(web, pg, "via {module}/ services (R for dashboard, W from WS handler)")` |
| `container-diagram.md:36` (cli → vec) | Same pattern: `Rel(cli, vec, "via news/ module")` |
| `container-diagram.md` prose | Add a note: "Container edges represent **process-level** connectivity. Module-level access remains gated by ADR-0003 / ADR-0008 — no module imports a foreign module's adapter." |

### B3 — Capital.com adapter ownership (warnings #2, #3)

| Item | Action |
|---|---|
| New file: `src/shared/clients/capital_com/` | Package: `client.py` (auth + raw HTTP), `dtos.py` (Pydantic models), `exceptions.py`. No business logic |
| `execution/` | Imports `shared.clients.capital_com.CapitalComClient`. Publishes `ExecutionService` Protocol: `place_order`, `modify_sl_tp`, `close_position` |
| `portfolio/` | Imports the same client. Publishes `PortfolioService` Protocol: `snapshot_account`, `sync_from_broker`. No `list_open()` (see B4) |
| `market/` | Imports the same client. Publishes `MarketDataService` Protocol: `get_ohlc`, `current_bar` |
| `src/composition.py` | Builds ONE `CapitalComClient` instance (auth-stateful — one session token) and injects it into all three services |
| `container-diagram.md` modules table | Split "Calls (modules)" into two columns: "Calls (modules)" and "Calls (external)". Each of `execution/`, `portfolio/`, `market/` gets `Capital.com REST (via shared/clients)` in the external column |
| `container-diagram.md` edges | Add `portfolio → capital_rest` and `market → capital_rest`. Keep `execution → capital_rest`. Or consolidate into `cli → capital_rest` labelled "via execution/portfolio/market" |
| `glossary.md` | Redefine "adapter-owner": "For single-consumer externals, the bundled consumer module. For multi-consumer externals, `shared/clients/<name>/`. The business modules consuming the client publish Protocol slices, not the client itself." |
| `component-diagrams/execution.md:116` | Remove the narrative "portfolio.sync_from_broker() ... calling our [execution] adapter under the hood" |

### B4 — `execution ↔ portfolio` cycle (warning #1)

`portfolio/` is **account state only** (money). Both arrows in the cycle are removed.

| Item | Action |
|---|---|
| `portfolio.list_open()` | **Remove** from `PortfolioService` Protocol |
| `data-model.md:32` "Computed views" entry | Replace: "**Open positions** — `execution.list_open_trades()` returns rows from `trades` where `status=FILLED AND closed_at IS NULL`. For the canonical broker view, the orchestrator may force `portfolio.sync_from_broker()` before a risk evaluation tick." |
| `risk/` dependencies | risk now calls `portfolio.snapshot_account()` for money AND `execution.list_open_trades()` for open positions — two independent arrows |
| `risk/` `Calls (modules)` column | Update: was `portfolio, analysis`; becomes `portfolio, analysis, execution` |
| `execution/` post-fill behaviour | `execution.handle_fill` and `execution.handle_close` write to `trades` and return. `execution.handle_close` calls `notifier.alert(trade)`. **No call to `portfolio`** |
| `container-diagram.md:70` portfolio "Calls (modules)" | Was: `execution (open positions), Capital.com (sync)`. Becomes: `(none)` (Capital.com moves to "Calls (external)") |
| `container-diagram.md:71` execution "Called by" | Drop `portfolio` from the list |
| `data-flow/hourly-chain.md` | Verify sequence: orchestrator → `portfolio.sync_from_broker()` (fresh account state) → `risk.evaluate(...)` (calls `portfolio.snapshot_account()` AND `execution.list_open_trades()`) → `execution.place_order(intent)`. No back-call from execution to portfolio |

## Transports decided (unchanged)

No transport changes. Everything remains direct in-process function calls (ADR-0004). New `shared/clients/capital_com/` exposes async methods; consumers `await` them. No event bus, no message queue.

## Cross-cutting decisions

| Concern | Decision |
|---|---|
| Authentication to Capital.com | One `CapitalComClient` instance with auth-stateful session. Composed at startup. All three consumer services share the same instance |
| Rate limiting | Centralised in `shared/clients/capital_com/client.py`. Consumers don't think about it |
| Error propagation from the broker | Typed exceptions in `shared/clients/capital_com/exceptions.py`: `BrokerAuthError`, `BrokerRateLimit`, `BrokerRejected`, `BrokerUnavailable`. Each consumer module decides how to surface them |
| Errors as data | Removed. Errors are logs. Critical errors trigger direct `notifier.alert(...)` from the call site (cf. cross-cutting.md update) |
| Module dependency graph | Acyclic. Topological order: `shared → {news, market, portfolio, notifier} → analysis → execution → risk → performance → {orchestrator, dashboard}` (notifier sits below execution since execution.handle_close calls it) |

## Trade-offs explicitly accepted

1. **`shared/` is no longer purely utilitarian.** It now hosts stateful HTTP clients under `shared/clients/`. Cost: glossary expansion. Win: no pseudo-business module like `broker_adapter/`.

2. **`portfolio/` is narrower (money only).** Cost: dashboard and risk now make **two** calls for "money + open positions" instead of one hybrid. No convenience aggregation. Win: clear single-responsibility, cycle breaks, ADR-0009 alignment.

3. **Positions SoT softened.** ADR-0005 keeps Capital.com as SoT for **account state**. For **open positions** between syncs, the operational read source is the local `trades` table (`status=FILLED AND closed_at IS NULL`). Cost: possible short-term drift if a broker-side cancellation/slippage goes unrecorded. Defence: ADR-0012 (client-side idempotency) + ADR-0011 (per-step TX) minimise drift; orchestrator forces `portfolio.sync_from_broker()` before risk evaluation.

4. **Errors not persisted as rows.** Cost: dashboard "Recent errors" panel cannot exist in v1 unless it reads from logs (no log shipper yet). Win: ADR-0016 becomes total, critical #1 disappears entirely.

5. **Container diagram labels become longer ("via {module}/...")** Cost: verbosity. Win: prevents future drift between process-level connectivity and module-level access.

## What we explicitly do NOT solve in v1

- **Live trading runtime** (ADR-0018 frozen)
- **Reconciliation cron** (ADR-0009 frozen) — no automatic "trades vs broker" drift detection
- **Dashboard errors view** — may not exist in v1; if needed, reads from structured logs in v2
- **Multi-broker support** — Capital.com is the only broker; `shared/clients/` pattern scales when IBKR or similar arrives
- **Hybrid `portfolio.list_open()` convenience aggregate** — not exposed. If genuine pain emerges in integration, revisit

## Pre-decisions for ADRs

### New ADRs

**ADR-0019 — Multi-consumer external clients live in `shared/clients/`**

- Status: Proposed
- Context: Capital.com REST is consumed by `execution/`, `portfolio/`, `market/`. Single-owner-bundle (Option 1 for adapters) would create a fat `ExecutionProtocol` mixing business operations with infrastructure proxies, and would entrench the `execution ↔ portfolio` cycle.
- Options considered:
  1. Single-owner bundle (Option 1) — rejected: see above.
  2. Low-level client in `shared/clients/`, each consumer publishes own Protocol slice (chosen).
  3. New top-level `broker_adapter/` module — rejected: introduces a non-business module with no tables and no Protocol API, awkward in glossary.
- Decision: Option 2. `shared/clients/capital_com/` houses the auth-stateful HTTP client. `execution/`, `portfolio/`, `market/` each import it and publish their own Protocol for their slice of operations. `src/composition.py` builds one singleton client.
- Consequences:
  - Positive: clean module Protocols, no cycle, easy mocking per module, future externals scale naturally.
  - Negative: `shared/` expands beyond pure utility. Glossary must explicitly carve out `shared/clients/`.
  - Mitigation: glossary entry; client SHALL contain no business logic (review enforcement).
- Related: ADR-0003, ADR-0005, ADR-0020, [`container-diagram.md`](../../docs/architecture/container-diagram.md), [`component-diagrams/execution.md`](../../docs/architecture/component-diagrams/execution.md)

**ADR-0020 — `portfolio/` is account-state only; positions are read via `execution/`**

- Status: Proposed
- Context: The previous model conflated "money" (account snapshots) and "open positions" inside `portfolio.list_open()`. This created a `portfolio → execution → portfolio` cycle and required reconciliation between the local `trades` table and broker `GET /positions`, which ADR-0009 explicitly forbids.
- Options considered:
  1. Keep `portfolio.list_open()` as hybrid aggregator — rejected: cycle, reconciliation contradiction.
  2. `portfolio/` = money only; positions live in `execution/`'s Protocol (chosen).
  3. New `positions/` module — rejected: overkill for v1, no separate `positions` table exists or is planned.
- Decision: Option 2. `PortfolioService` exposes `snapshot_account`, `sync_from_broker` only. Open positions are read via `execution.list_open_trades()` (status filter on `trades` table). `risk/` calls both modules independently.
- Consequences:
  - Positive: cycle broken; module graph acyclic; clear single-responsibility.
  - Negative: dashboard and risk make two calls for "money + positions"; possible short-term drift between local trades and broker reality (mitigated by ADR-0012, ADR-0011, and forced sync before risk evaluation).
- Related: ADR-0005 (softened), ADR-0009, ADR-0011, ADR-0012, [`data-model.md`](../../docs/architecture/data-model.md), [`data-flow/hourly-chain.md`](../../docs/architecture/data-flow/hourly-chain.md)

### ADR amendments (not new files — edits in place)

**ADR-0005 (Capital.com as source of truth) — amendment**

- Soften scope: Capital.com is SoT for **account state** (equity, balance, margin). For **open positions** between explicit syncs, the operational read source is the local `trades` table; broker `GET /positions` is consulted on demand (via `portfolio.sync_from_broker()` before risk evaluation) but not in every read path. Cross-reference ADR-0020.

**ADR-0008 (news/ owns vector store) — amendment**

- Add clarifying paragraph: "Container-diagram edges between processes (`web`, `cli`) and Qdrant represent **process-level** TCP connectivity; module-level access remains gated. No module other than `news/` imports a Qdrant client." Cross-reference the relabelled `container-diagram.md` edges.

**ADR-0016 (logs-only observability) — amendment**

- Make total: "v1 ships structured JSON logs to stdout. **There is no `errors` table.** Critical errors trigger direct `notifier.alert(...)` calls from the error site; persistence of errors as rows is explicitly out of scope until a log shipper is introduced in v2."

## Mechanical doc fixes (not requiring ADR pre-decisions)

Listed for the `/write-architecture` (or direct edit) pass that follows this session:

- `container-diagram.md` modules table: split column into "Calls (modules)" and "Calls (external)"
- `container-diagram.md`: add `portfolio → capital_rest`, `market → capital_rest` edges; relabel `web → vec` and `web → pg` to "via {module}/"
- `data-model.md`: remove `errors` row; update "Open positions" computed view per B4
- `glossary.md`: redefine `adapter-owner`; fix horizon casing drift (warning #5 — pick uppercase OR lowercase canonically); reconcile module count vs bounded-context count (warning #4)
- `component-diagrams/execution.md`: drop the "portfolio.sync_from_broker() calling our [execution] adapter" narrative; remove `portfolio → svc` reference if it's about open positions
- `data-flow/hourly-chain.md`: add failure-mode entry for `portfolio.sync_from_broker()` 5xx (warning #7) — likely "abort tick, log, alert via notifier"
- `risks.md` / ADR-0006: propagate RA-2b (warning #8) — extend ADR-0006 Risk note OR add explicit "dedupe-on-receive policy is RA-2b-safe"

## Interim diagrams

### Updated module dependency graph (acyclic)

```mermaid
flowchart LR
    subgraph clients["External clients (where the client code lives)"]
        direction TB
        cc["shared/clients/capital_com"]
        news_clients["news/ — news adapters<br/>(GDELT/NewsAPI/Finnhub/EODHD)"]
        qwen_client["analysis/ — Qwen"]
        llm_client["analysis/ — Strong LLM"]
        qdrant_client["news/ — Qdrant"]
        tg_client["notifier/ — Telegram"]
        ws_client["web/ — Capital.com WS"]
    end

    subgraph mods["Modules (Protocol-gated)"]
        orch["orchestrator/"]
        ns["news/"]
        an["analysis/"]
        mk["market/"]
        rk["risk/"]
        pf["portfolio/"]
        ex["execution/"]
        pr["performance/"]
        nt["notifier/"]
        db["dashboard/"]
    end

    orch --> ns
    orch --> an
    orch --> rk
    orch --> ex
    orch --> nt
    orch --> pf

    an --> ns
    an --> mk

    rk --> pf
    rk --> ex
    rk --> an

    pr --> an
    pr --> ex
    pr --> mk

    ex --> nt

    db --> ns
    db --> an
    db --> rk
    db --> pf
    db --> ex
    db --> pr

    mk -.imports.-> cc
    pf -.imports.-> cc
    ex -.imports.-> cc
```

Solid arrows = module-level dependency (Protocol injection). Dashed = direct import of a `shared/clients/` client.

### `risk/` dependency change (before/after)

```mermaid
flowchart LR
    subgraph before["BEFORE (cycle)"]
        rk1["risk/"]
        pf1["portfolio/"]
        ex1["execution/"]
        rk1 --> pf1
        rk1 --> ex1
        pf1 -->|list_open| ex1
        ex1 -->|after fill| pf1
    end

    subgraph after["AFTER (acyclic)"]
        rk2["risk/"]
        pf2["portfolio/<br/>money only"]
        ex2["execution/"]
        rk2 -->|snapshot_account| pf2
        rk2 -->|list_open_trades| ex2
    end
```

## Open questions for next session

None blocking. The mechanical doc fixes (`/write-architecture` or direct edits) are deterministic from the decisions above.

If during `/write-architecture` a new contradiction surfaces, return to grilling with a focused topic.

## Verification checklist for `/architecture-review` after `/write-architecture`

- [ ] `errors` table absent from `data-model.md`, `container-diagram.md`, and all schema references
- [ ] `web → vec` edge relabelled or removed; ADR-0008 amendment present
- [ ] `shared/clients/capital_com` referenced in `container-diagram.md`, ADR-0019 exists
- [ ] `portfolio.list_open()` absent from `component-diagrams/portfolio.md` (if exists) and from any module API listings; ADR-0020 exists
- [ ] No `execution → portfolio` edge in `container-diagram.md` or any component diagram
- [ ] No `portfolio → execution` edge in `container-diagram.md` or any component diagram
- [ ] ADR-0005 amendment present, cross-referenced from ADR-0020
- [ ] ADR-0016 amendment present (no errors table)
- [ ] `risk/` "Calls (modules)" updated to include `execution`
- [ ] Hourly-chain failure table covers `portfolio.sync_from_broker()` 5xx
- [ ] Horizon casing consistent across glossary, data-model, snapshot-collector
- [ ] Module count vs bounded-context count reconciled
