# ADR-0018: Demo-only execution in v1; live via config switch in v2

- **Status**: Accepted
- **Date**: 2026-05-13

## Context

Hedge1 will execute trades on Capital.com. Capital.com offers both a demo (paper) account and a live (real money) account, both via the same API surface with different endpoints / credentials.

The system is being built and the LLM hypothesis ([`../architecture/risks.md`](../architecture/risks.md), RA-5) has not been validated. Letting it touch real money before we have a forward dataset would be reckless.

## Decision

**v1 ships demo-only. v2 enables live trading via a config switch (no architectural change required).**

### How

- The `execution/` module's broker adapter is configured by `.env`:
  ```
  CAPITAL_COM_MODE=demo   # or "live"
  CAPITAL_COM_API_KEY=...
  CAPITAL_COM_DEMO_BASE_URL=https://demo-api-capital.backend-capital.com/
  CAPITAL_COM_LIVE_BASE_URL=https://api-capital.backend-capital.com/
  ```
- `CapitalComAdapter.__init__` selects the base URL from the mode.
- A startup safety check refuses to boot if `CAPITAL_COM_MODE=live` and `LIVE_TRADING_CONFIRMED=true` is not set as a separate explicit override. (Two flags so a typo doesn't enable live.)

## Consequences

**Positive**:
- The architecture is right-sized for live trading from day one without committing to it.
- All the discipline (idempotency, FSM, cap, alerts, logs) is exercised on demo before any real money is at stake.
- Switching to live for a v2 dataset comparison is a config change.

**Negative**:
- Some live-trading features are deferred:
  - **Risk safeguards for real money** — additional max-loss-per-day, max-position-size-per-asset, drawdown alerts. These don't exist for demo because the cost of being wrong is zero.
  - **Reconciliation cron** ([`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md)) — we explicitly skip it for demo. Going live should add a daily reconciliation.
- We risk the implicit assumption that demo behaves identically to live. Order rejections, fill latencies, slippage may differ.

## What's required before flipping to live (v2 gate)

A short pre-live checklist, NOT inferred from this ADR but explicitly required:

- [ ] Forward dataset analysis ([`../architecture/risks.md`](../architecture/risks.md), RA-5) shows positive edge.
- [ ] At least one daily reconciliation job written.
- [ ] Hard daily-loss cap implemented (analogous to the LLM cap [`0015-llm-cost-cap.md`](0015-llm-cost-cap.md)).
- [ ] Manual end-to-end test on demo: place, partial fill, SL hit, TP hit, manual close (then revert "no manual" rule).
- [ ] Both `CAPITAL_COM_MODE=live` AND `LIVE_TRADING_CONFIRMED=true` set explicitly.

When v2 happens, these become additional ADRs (likely 0019, 0020, 0021).

## What this rules out for v1

- Real-money trading.
- A single env var that flips live (we require two).
- Anything that depends on live-only Capital.com features (e.g. real-time trade fees, real account funding flows).

## Related

- [`0001-modular-monolith.md`](0001-modular-monolith.md)
- [`0005-capital-com-as-sot.md`](0005-capital-com-as-sot.md)
- [`0009-no-reconciliation-cron.md`](0009-no-reconciliation-cron.md)
- [`../architecture/risks.md`](../architecture/risks.md)
