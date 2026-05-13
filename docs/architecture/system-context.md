# System Context

> C4 Level 1: Hedge1 + the external world.
> See [`container-diagram.md`](container-diagram.md) for what's inside the box.

## Diagram

```mermaid
C4Context
    title System Context — Hedge1

    Person(trader, "Trader", "Single user — owns the system, monitors via dashboard and Telegram")

    System(hedge1, "Hedge1", "News-driven signal generation + auto-execution on Capital.com demo")

    System_Ext(news_apis, "News APIs", "GDELT / NewsAPI / Finnhub / EODHD — sources of raw news")
    System_Ext(capital, "Capital.com (Demo)", "Broker — price data + order execution + portfolio state")
    System_Ext(strong_llm, "Strong LLM API", "GPT / Claude — signal generation")
    System_Ext(qwen, "Qwen (Ollama/vLLM)", "Local LLM — relevance scoring (runs on home server)")
    System_Ext(telegram, "Telegram Bot API", "Notification channel")
    System_Ext(cron, "System cron", "Hourly + per-signal snapshot triggers")

    Rel(trader, hedge1, "Views dashboard, configures asset universe")
    Rel(trader, telegram, "Receives push notifications")
    Rel(cron, hedge1, "Triggers hourly chain + snapshot collectors")
    Rel(hedge1, news_apis, "Pulls news hourly with watermark", "HTTPS")
    Rel(hedge1, capital, "OHLC, places orders, subscribes to events", "REST + WebSocket")
    Rel(hedge1, strong_llm, "Sends news + price context, gets signal JSON", "HTTPS")
    Rel(hedge1, qwen, "Sends news, gets relevance scores", "HTTP")
    Rel(hedge1, telegram, "Pushes notifications on signal/trade events", "HTTPS")
```

## Actors

- **Trader** — the single human user. Owns the deployment, configures the asset universe, reviews the dashboard, receives Telegram notifications. Does not execute trades manually (system owns the broker account, see [`../adr/0009-no-reconciliation-cron.md`](../adr/0009-no-reconciliation-cron.md)).

## External systems

| System | Role | Transport | Notes |
|---|---|---|---|
| **News APIs** (GDELT, NewsAPI, Finnhub, EODHD, …) | Source of raw news | HTTPS, hourly pull with `published_after` watermark | Set is plug-in: each adapter owns its own rate limit and watermark. |
| **Capital.com (Demo)** | Broker — price data, order execution, position state. **Source of truth** for portfolio. | REST (orders, OHLC) + WebSocket (price stream; trade events TBD — see [`risks.md`](risks.md)) | Demo only in v1. Live via config switch in v2 ([`../adr/0018-demo-only-execution.md`](../adr/0018-demo-only-execution.md)). |
| **Strong LLM API** (GPT or Claude) | Signal generation — direction/horizon/confidence per news | HTTPS | Hard daily/monthly USD cap enforced on our side ([`../adr/0015-llm-cost-cap.md`](../adr/0015-llm-cost-cap.md)). |
| **Qwen (Ollama / vLLM)** | Local relevance filter for news, scores per asset | HTTP to a sidecar container on the same host | Runs on the home server, ideally GPU. Fallback chain to a cheap remote LLM if down ([`../adr/0013-llm-filter-fallback-chain.md`](../adr/0013-llm-filter-fallback-chain.md)). |
| **Telegram Bot API** | Notification channel — every signal + every trade event | HTTPS | One-way (push only); no command surface in v1. |
| **System cron** | External scheduler — invokes Typer CLI commands | Local exec | Hourly chain + per-signal snapshot collection at +1h/+4h/+1d/+3d/+7d. No in-process scheduler ([`../adr/0010-two-entrypoints.md`](../adr/0010-two-entrypoints.md)). |

## What's inside (one-line)

Hedge1 is a single-process modular monolith that:
- Pulls news for 6 instruments hourly with per-source watermarks
- Filters relevance with a local LLM, generates signals with a remote LLM
- Lets a Risk module sizing/SL/TP a signal into a TradeIntent
- Executes the TradeIntent against Capital.com demo
- Tracks the actual price movement of every signal at fixed horizons for an offline dataset
- Notifies the trader via Telegram on every signal and every trade event

## Boundaries

- **Single user, no auth.** Hardcoded for one trader. No `user_id` columns. Adding multi-user = full schema migration ([`../adr/0001-modular-monolith.md`](../adr/0001-modular-monolith.md)).
- **Demo trading only.** No live money in v1.
- **No PII.** The system handles news (public) and trading (single-account) data. No personal data of others.
- **No compliance scope.** Personal use, single jurisdiction (the trader's own).
- **Data residency.** Local home server. No cloud.

## Out of scope (explicit)

See [`../adr/`](../adr/) and [`risks.md`](risks.md) for full lists. Highlights:
- Multi-user / SaaS
- Live broker execution (deferred to v2)
- ML/statistical post-processing of signals (deferred — needs forward dataset first)
- Backtest on historical news (only forward dataset)
- Reconciliation cron between our DB and broker
- Metrics/traces (only structured logs in v1)
