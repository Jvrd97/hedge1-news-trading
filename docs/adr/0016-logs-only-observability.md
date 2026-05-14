# ADR-0016: Logs-only observability in v1 (structured JSON, no metrics, no traces, no errors table)

- **Status**: Accepted
- **Date**: 2026-05-13
- **Amended**: 2026-05-13 (made total — `errors` table removed; critical errors trigger `notifier.alert()` directly)
- **Amended**: 2026-05-14 (issue-4 grilling — `notifier/` module deferred to slice #5; until then critical alerts are marked via `event_class: "critical_alert"` field in JSON log `extra=` dict for grepability; logs go to stdout, not file — Docker logging driver handles persistence/rotation)

## Context

Hedge1 runs hourly. There is one user. There are no SLOs, no on-call rotation, no scaling concerns. The standard "production-ready" observability triad (logs + metrics + traces) is overkill at this scale. But going with no observability at all means debugging an hourly chain failure becomes a forensic exercise.

## Options considered

1. **Logs only** — structured JSON with correlation IDs, written to stdout (Docker logging driver handles persistence). Critical errors are marked with `event_class: "critical_alert"` in log extras; in v1 these are stdout-only, slice #5 will add `notifier/` to ship them as Telegram alerts.
2. **Logs + Prometheus + Grafana** — counters per module, dashboard with time series.
3. **Logs + Sentry** — Sentry for error reporting only.
4. **Full observability** — logs + metrics + traces (OpenTelemetry).

## Decision

**Option 1: structured JSON logs only.**

- `python-json-logger` (the actual implementation, see `shared/logging.py`) produces one JSON line per log event with: `ts`, `level`, `module`, `correlation_id`, `event`, plus event-specific fields.
- `correlation_id` is set at the top of each chain run and propagated via `contextvars` so every log line in the run is taggable.
- **Logs go to stdout** as JSON lines. Docker's logging driver (`json-file`, `journald`, or whatever the host runs) handles persistence and rotation. The application does not write to files.
- Errors are emitted as JSON log lines (`level=ERROR`, `error_class`, `error_message`, stack trace in a separate field). **There is no `errors` table.**
- **Critical errors (v1)**: emitted via `logger.exception(...)` with `event_class: "critical_alert"` in `extra=` dict. Slice #5 will introduce `notifier/` and replace these with `notifier.alert(level, module, function, exc, context)` while keeping the same `event_class` marker for backward grepability. Until slice #5: critical alerts are visible via `docker compose logs | jq 'select(.event_class == "critical_alert")'`.
- Operational metrics (signals/hour, fill rate, LLM spend, etc.) are reconstructed from the DB on the dashboard — we do not run a metrics backend.

## Consequences

**Positive**:
- Zero ops overhead. No Prometheus, no Grafana, no Sentry account.
- All operational state is queryable in one place: SQL on the running Postgres.
- Logs are simple to grep, ship somewhere later if needed.

**Negative**:
- No time-series view of spending or throughput unless we build it on the dashboard.
- No alerting on slow trends (e.g. "p99 LLM latency creeping up over a week"). For a hourly system, the trader notices.
- No distributed tracing across LLM call → broker call. For a single process, stack traces in logs cover it.

## When to add things

- **`notifier/` module**: slice #5 — wraps the existing `event_class: "critical_alert"` log marker and ships to Telegram (or other channel). No code changes elsewhere required; just a new wrapper that mirrors the existing logger call.
- **Sentry**: when log + Telegram alert noise becomes painful, or we want stack-trace dedup. One environment variable, one decorator on `notifier/` write paths.
- **Prometheus + Grafana**: when we have actual operational pain that needs a time-series view, or when we extract `analysis/` to its own service ([`0001-modular-monolith.md`](0001-modular-monolith.md) migration path).
- **OpenTelemetry**: when we have multiple services (post-extraction) and need to correlate calls across them.

These are explicit follow-ups, not "we'll get to it eventually". The decision is to not pay the cost until we feel the pain.

## Logging conventions

- One JSON object per line. Fields: `ts`, `level`, `module`, `correlation_id`, `event`, plus event-specific fields.
- Event names are dot-namespaced: `news.fetch.started`, `analysis.signal.generated`, `execution.order.placed`, `execution.order.rejected`.
- **Never log** API keys, prompt bodies, full request/response payloads of LLM calls. Token counts and model name are fine.
- Errors include `error_class`, `error_message`. Stack traces go in a separate field for grepability.

## What this rules out

- An `errors` table in the schema.
- Any module writing error records to the DB. Errors are logs, not data.
- A reconciliation between the `errors` table and Telegram alerts (the table is gone; the marker on the log line is the call site's direct responsibility — the `notifier/` wrapper from slice #5 will read those markers).
- A "Recent errors" dashboard panel in v1. If we want one in v2, we add a log shipper / search backend; that decision lives in a future ADR.

## Related

- [`0015-llm-cost-cap.md`](0015-llm-cost-cap.md)
- [`../architecture/cross-cutting.md`](../architecture/cross-cutting.md)
