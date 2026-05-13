# Risky Assumptions Register

> Architectural premises that we cannot validate from documentation alone. If any of these turns out false, parts of the architecture must be redesigned.
> Source: grilling 2026-05-13.

## Status legend

- ✅ **Confirmed** — empirically validated; the architecture stands.
- ⚠️ **Partially confirmed** — some aspects validated, others open.
- ❓ **Unverified** — assumption stands but no evidence yet.
- ❌ **Falsified** — assumption fails; architecture needs change documented in the relevant ADR.

## Register

| # | Assumption | Status | Impact if false | Validation method |
|---|---|---|---|---|
| **RA-1** | Capital.com API supports `client_request_id` (or equivalent header) for trading-operation idempotency. | ❌ **NOT confirmed** by public docs. **Treated as FALSE** — see [`../adr/0012-client-side-order-idempotency.md`](../adr/0012-client-side-order-idempotency.md). | Order dedup is fully on our side: UNIQUE on `trade_intents.id`, status FSM, reconciliation check before send. We pass `client_request_id` defensively but never rely on broker dedup. | Email Capital.com support; revise upward if confirmed. |
| **RA-2** | Capital.com provides WebSocket events for **position state changes** (open / close / SL hit / TP hit). | ⚠️ **Partially confirmed**: WS exists for **price stream** (40-instrument cap, sufficient for our 6). **Position event support — not documented publicly.** | If absent → `position-sync` fast cron (5–10 min) running `portfolio.sync_from_broker()` to detect closed trades; remove WS-based close fanout. ADR-006 splits into 6a (price stream — keep) and 6b (close detection — TBD). | Sandbox spike (1–2 days) + Capital.com support. |
| **RA-2b** | WS delivery semantics: at-least-once, message IDs, replay/snapshot on reconnect. | ⚠️ Unknown by docs, but **handler is already RA-2b-safe** ([`../adr/0006-websocket-inside-fastapi.md`](../adr/0006-websocket-inside-fastapi.md) §6c): dedupe-on-receive in `web/ws_listener.py` (skip if matching `trades.closed_at IS NOT NULL`) + reconnect-time sweep against `GET /positions`. Stands regardless of broker semantics. | Sandbox spike still recommended to learn semantics, but architecture does not change based on outcome. |
| **RA-3** | Qwen on the home server gives acceptable latency (<5 s per news) and quality (relevance scores correlate with manual review). | ❓ Unverified | If too slow or noisy → switch primary filter to a cheap remote LLM permanently (cost ↑, ADR-013 still applies but ordering changes). | Local benchmark with 100 real news items after first week of news collection. |
| **RA-4** | News APIs deliver enough signal-rich news per hour for our 6 instruments to make the dataset accumulate at usable rate (target: ≥ 5 relevant news/day across the universe). | ❓ Unverified | If volume too low → broaden source list (add more APIs, lower per-source dedupe threshold). Architecture unaffected; only `news/` adapter set grows. | Pilot week — run only `news.fetch_recent` + `analysis.score`, count `qwen_relevance_score ≥ 0.3` events per asset per day. |
| **RA-5** | Strong LLM on hourly news produces some statistical edge over random direction. | ❓ Unverified — **this is the project hypothesis**. | If false → product hypothesis fails. Architecture is exactly the apparatus to test this; no rework needed. | Build the system, collect dataset for 4–6 weeks, run analysis on `signals` × `signal_outcomes`. |

## Pre-implementation gates

Two gates must complete before locking ADRs that depend on them:

### Gate 1 — Capital.com API spike

**Owner**: trader (single user). **Estimated**: 1–2 days self-driven, 1–14 days for support reply (parallel).

**Self-driven checklist**:
- [ ] Obtain demo API key, authenticate via `POST /session`, capture session lifetime.
- [ ] Open a WebSocket session, subscribe to 5 instruments (BRENT, SPY, QQQ, JETS, XLE — VIX may not be available on demo; record).
- [ ] Capture every WS message type observed over a 30-minute window. **Specifically look for**: account events, order events, position events, fill events. If only price ticks → RA-2 falsified.
- [ ] Force a reconnect (kill connection); observe whether the server replays missed events or only resumes live.
- [ ] Place a demo market order via REST; capture full response. Identify: order ID, deal reference, status, server timestamp.
- [ ] Set a tight SL/TP, wait for hit; observe what arrives via WS vs what `GET /positions` returns at poll time.
- [ ] Test sending two orders with identical `client_request_id` (or equivalent header from docs); observe whether broker dedupes or accepts both.

**Support email checklist** (parallel):
- [ ] Server-side idempotency for `POST /positions` and related endpoints — what header / param, what TTL, what response on duplicate?
- [ ] WebSocket — full list of subscribable channels and event types. Specifically: trade/position events?
- [ ] If WS supports trade events: delivery guarantee (at-least-once / exactly-once)? Message IDs? Replay buffer on reconnect?
- [ ] Recommended pattern for execution confirmation — synchronous REST response sufficient, or async polling required?

**Output**: update this file's status column for RA-1, RA-2, RA-2b. Update affected ADRs (006, 012). If WS does not include trade events, add ADR-019 for `position-sync` fast cron.

### Gate 2 — Qwen benchmark

**Owner**: trader. **Estimated**: 1 day after a week of news collection.

**Checklist**:
- [ ] Collect 100 real news items via `news.fetch_recent`.
- [ ] Score them with Qwen; record latency per call.
- [ ] Manually label 30 of them for true relevance per asset.
- [ ] Compare Qwen scores to manual labels — is there usable signal?

**Output**: update RA-3. If Qwen's quality is poor, demote it in [`../adr/0013-llm-filter-fallback-chain.md`](../adr/0013-llm-filter-fallback-chain.md) — primary becomes the cheap remote LLM.

## Action timeline

| Action | Blocks | Can start |
|---|---|---|
| Gate 1 self-driven spike | Lock of ADR-006, ADR-012, possible new ADR-019 | Now (before any module implementation) |
| Gate 1 support email | Final lock of same ADRs | Now (parallel) |
| Gate 2 Qwen benchmark | Lock of ADR-013 ordering | After 1 week of `news.fetch_recent` running |
| Pilot week (RA-4) | Confidence in source set | After Gate 1 unblocks orchestrator implementation |
| Dataset analysis (RA-5) | Project go/no-go decision | After 4–6 weeks of full chain running |
