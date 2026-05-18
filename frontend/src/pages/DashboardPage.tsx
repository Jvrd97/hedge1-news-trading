/**
 * Single-screen dashboard: composes existing endpoints into one overview.
 *
 * Sections:
 *   - Account: equity, balance, available, P&L (broker-side).
 *   - Trades: realized P&L, win/loss split, status donut, open count.
 *   - Pipeline: phase progress, signals created, last/next hourly chain run.
 *   - LLM: cost + decision donut for the rolling window.
 *   - Tradeable epics: counter + one-click backfill for all of them.
 *
 * All data refreshes via the per-hook polling intervals already configured
 * elsewhere; this page only reads. No new backend endpoints are introduced
 * except `/api/orchestrator/schedule` for the countdown.
 */

import { useEffect, useState } from "react";

import { useAccountQuery, useSyncAccountMutation } from "@/api/account";
import { useEpicsQuery } from "@/api/epics";
import { useLlmStatsQuery } from "@/api/llm";
import { useBackfillPricesMutation } from "@/api/prices";
import { useScheduleQuery } from "@/api/schedule";
import {
  usePipelineProgressQuery,
  useRunPipelineMutation,
  useSignalsQuery,
} from "@/api/signals";
import { useTradesQuery, type Trade } from "@/api/trades";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Donut, type DonutSegment } from "@/components/Donut";

// ── trade-side analytics (client-only — derives realized P&L from the
//    /api/trades payload that already exists). ───────────────────────────────

interface PnlBuckets {
  realized: number;
  wins: number;
  losses: number;
  open: number;
  closed: number;
  byStatus: Record<string, number>;
}

function bucketizeTrades(trades: Trade[]): PnlBuckets {
  const buckets: PnlBuckets = {
    realized: 0,
    wins: 0,
    losses: 0,
    open: 0,
    closed: 0,
    byStatus: {},
  };
  for (const t of trades) {
    // Bucket label: FAILED rows stay FAILED even if closed_at is set (broker
    // rejection still writes the rejection time). Otherwise CLOSED if
    // closed_at is set, else the raw FSM status.
    const bucketKey =
      t.status === "FAILED"
        ? "FAILED"
        : t.closed_at !== null
          ? "CLOSED"
          : t.status;
    buckets.byStatus[bucketKey] = (buckets.byStatus[bucketKey] ?? 0) + 1;
    if (t.status === "FAILED") continue;
    if (t.closed_at === null) {
      buckets.open += 1;
      continue;
    }
    buckets.closed += 1;
    if (t.closed_price === null) continue;
    const entry = Number(t.entry_price_estimate);
    const exit = Number(t.closed_price);
    const size = Number(t.size);
    const sign = t.direction === "BUY" ? 1 : -1;
    const pnl = (exit - entry) * size * sign;
    buckets.realized += pnl;
    if (pnl >= 0) buckets.wins += 1;
    else buckets.losses += 1;
  }
  return buckets;
}

const STATUS_COLORS: Record<string, string> = {
  PENDING: "#a1a1aa",
  SENT: "#60a5fa",
  CONFIRMED: "#34d399",
  FAILED: "#f87171",
  CLOSED: "#94a3b8",
};

const DECISION_COLORS: Record<string, string> = {
  relevant: "#34d399",
  irrelevant: "#71717a",
  classified: "#22d3ee",
  no_epic: "#a78bfa",
  signal: "#10b981",
  none: "#6b7280",
  budget_exceeded: "#f59e0b",
  openai_error: "#ef4444",
  quote_error: "#ef4444",
  classify_error: "#ef4444",
  filter_down_fail_closed: "#ef4444",
  no_tradeable_epics: "#f59e0b",
};

// ── live countdown for the next hourly tick ────────────────────────────────

function useCountdown(targetIso: string | undefined) {
  // Re-render once a second so the visible mm:ss ticks down; we re-fetch the
  // backend value every 10s separately to avoid clock drift compounding.
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!targetIso) return;
    const id = setInterval(() => setTick((t) => t + 1), 1_000);
    return () => clearInterval(id);
  }, [targetIso]);
  if (!targetIso) return null;
  void tick;
  const remaining = Math.max(
    0,
    Math.floor((new Date(targetIso).getTime() - Date.now()) / 1_000),
  );
  const mm = Math.floor(remaining / 60);
  const ss = remaining % 60;
  return `${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}

function formatMoney(value: number | string, currency = "€"): string {
  const n = typeof value === "string" ? Number(value) : value;
  if (!Number.isFinite(n)) return "—";
  return `${currency}${n.toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function formatRelative(iso: string | null | undefined): string {
  if (!iso) return "—";
  const ms = Date.now() - new Date(iso).getTime();
  if (ms < 0) return "future";
  const s = Math.floor(ms / 1_000);
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

// ── individual cards ───────────────────────────────────────────────────────

function AccountCard() {
  const { data, isLoading, isError } = useAccountQuery();
  const sync = useSyncAccountMutation();
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">Account</CardTitle>
          <Button
            size="sm"
            variant="outline"
            disabled={sync.isPending}
            onClick={() => sync.mutate()}
            className="h-7 text-[11px]"
          >
            {sync.isPending ? "Syncing…" : "Sync"}
          </Button>
        </div>
        <CardDescription className="text-xs">
          {data ? `${data.account_id} · synced ${formatRelative(data.synced_at)}` : "—"}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        {isLoading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : isError || !data ? (
          <p className="text-sm text-muted-foreground">
            No snapshot. Hit Sync to pull from the broker.
          </p>
        ) : (
          <>
            <div className="flex items-baseline justify-between">
              <span className="text-xs uppercase text-muted-foreground">Equity</span>
              <span className="text-2xl font-semibold tabular-nums">
                {formatMoney(data.equity, data.currency === "EUR" ? "€" : "$")}
              </span>
            </div>
            <div className="grid grid-cols-3 gap-2 text-xs">
              <Stat label="Balance" value={formatMoney(data.balance)} />
              <Stat label="Available" value={formatMoney(data.available)} />
              <Stat
                label="P&L (broker)"
                value={formatMoney(data.profit_loss)}
                positive={Number(data.profit_loss) >= 0}
              />
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function Stat({
  label,
  value,
  positive,
}: {
  label: string;
  value: string;
  positive?: boolean;
}) {
  const tone =
    positive === undefined
      ? ""
      : positive
      ? "text-emerald-400"
      : "text-red-400";
  return (
    <div className="rounded border border-border p-2">
      <div className="text-[10px] uppercase text-muted-foreground tracking-wide">
        {label}
      </div>
      <div className={`text-sm font-mono tabular-nums ${tone}`}>{value}</div>
    </div>
  );
}

function TradesCard() {
  const { data, isLoading } = useTradesQuery(200);
  const buckets = bucketizeTrades(data ?? []);
  const statusSegments: DonutSegment[] = Object.entries(buckets.byStatus).map(
    ([s, v]) => ({
      label: s,
      value: v,
      color: STATUS_COLORS[s] ?? "#52525b",
    }),
  );
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Trades · realized P&L</CardTitle>
        <CardDescription className="text-xs">
          {isLoading
            ? "Loading…"
            : `${data?.length ?? 0} total · ${buckets.open} open · ${buckets.closed} closed`}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap items-center justify-around gap-4">
        <div className="flex flex-col items-center">
          <div
            className={`text-3xl font-semibold tabular-nums ${
              buckets.realized >= 0 ? "text-emerald-400" : "text-red-400"
            }`}
          >
            {buckets.realized >= 0 ? "+" : ""}
            {formatMoney(buckets.realized)}
          </div>
          <div className="text-[10px] uppercase text-muted-foreground tracking-wide">
            Closed P&L (demo)
          </div>
          <div className="text-xs text-muted-foreground mt-1">
            <span className="text-emerald-400">{buckets.wins}W</span>
            {" / "}
            <span className="text-red-400">{buckets.losses}L</span>
          </div>
        </div>
        <Donut
          segments={statusSegments}
          centerLabel={data?.length ?? 0}
          centerSub="status"
        />
      </CardContent>
    </Card>
  );
}

function PipelineCard() {
  const { data: progress } = usePipelineProgressQuery();
  const { data: schedule } = useScheduleQuery();
  const { data: signals } = useSignalsQuery(20);
  const pipelineMutation = useRunPipelineMutation();
  const countdown = useCountdown(schedule?.next_run);
  const running = progress?.running ?? false;
  const pct =
    progress && progress.total > 0
      ? Math.round((progress.done / progress.total) * 100)
      : 0;
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">Pipeline</CardTitle>
          <div className="flex items-center gap-2">
            {running ? <Badge variant="secondary">running…</Badge> : null}
            <Button
              size="sm"
              variant="outline"
              disabled={running || pipelineMutation.isPending}
              onClick={() => pipelineMutation.mutate()}
              className="h-7 text-[11px]"
            >
              Run now
            </Button>
          </div>
        </div>
        <CardDescription className="text-xs">
          Hourly chain · cron {schedule?.cron_expr ?? "—"}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 gap-2 text-xs">
          <Stat
            label="Next run in"
            value={countdown ?? "—"}
          />
          <Stat
            label="Last finished"
            value={formatRelative(schedule?.last_run_finished_at)}
          />
          <Stat
            label="Phase"
            value={progress?.phase ?? "idle"}
          />
          <Stat
            label="Signals created"
            value={String(progress?.signals_created ?? 0)}
          />
        </div>
        <div>
          <div className="flex justify-between text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
            <span>{running ? "Current run" : "Last run"}</span>
            <span>
              {progress?.done ?? 0} / {progress?.total ?? 0} · {pct}%
            </span>
          </div>
          <div className="h-2 w-full rounded bg-muted overflow-hidden">
            <div
              className="h-full bg-emerald-500 transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
        </div>
        <div className="text-[11px] text-muted-foreground">
          Recent: {signals?.length ?? 0} signals in last batch
        </div>
      </CardContent>
    </Card>
  );
}

function LlmCard() {
  const { data: stats } = useLlmStatsQuery("24h");
  const decisionSegments: DonutSegment[] = stats
    ? Object.entries(stats.decision_counts).map(([d, v]) => ({
        label: d,
        value: v,
        color: DECISION_COLORS[d] ?? "#a3a3a3",
      }))
    : [];
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">AI calls · 24h</CardTitle>
        <CardDescription className="text-xs">
          {stats?.total_calls ?? 0} calls · borderline {stats?.borderline_count ?? 0}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap items-center justify-around gap-4">
        <Donut
          segments={decisionSegments}
          centerLabel={stats?.total_calls ?? 0}
          centerSub="decisions"
        />
        <div className="flex flex-col gap-2 text-xs min-w-[140px]">
          <Stat
            label="Qwen avg conf"
            value={
              stats?.qwen_confidence_avg !== null && stats?.qwen_confidence_avg !== undefined
                ? stats.qwen_confidence_avg.toFixed(3)
                : "—"
            }
          />
          <Stat
            label="Conf min / max"
            value={
              stats?.qwen_confidence_min !== null && stats?.qwen_confidence_min !== undefined
                ? `${stats.qwen_confidence_min.toFixed(2)} / ${(stats.qwen_confidence_max ?? 0).toFixed(2)}`
                : "—"
            }
          />
        </div>
      </CardContent>
    </Card>
  );
}

function EpicsCard() {
  const { data: epics, isLoading } = useEpicsQuery();
  const backfill = useBackfillPricesMutation();
  const tradeable = (epics ?? []).filter((e) => e.tradeable);
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">Tradeable epics</CardTitle>
          <Button
            size="sm"
            variant="outline"
            disabled={backfill.isPending || tradeable.length === 0}
            onClick={() => backfill.mutate()}
            className="h-7 text-[11px]"
          >
            {backfill.isPending ? "Backfilling…" : "Backfill all"}
          </Button>
        </div>
        <CardDescription className="text-xs">
          {isLoading
            ? "Loading…"
            : `${tradeable.length} of ${epics?.length ?? 0} marked tradeable`}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        {tradeable.length === 0 ? (
          <p className="text-xs text-muted-foreground">
            None active — open the Epics tab to enable tradeable instruments.
          </p>
        ) : (
          <div className="flex flex-wrap gap-1.5">
            {tradeable.slice(0, 24).map((e) => (
              <Badge key={e.epic} variant="success" className="font-mono text-[10px]">
                {e.epic}
              </Badge>
            ))}
            {tradeable.length > 24 ? (
              <span className="text-xs text-muted-foreground self-center">
                +{tradeable.length - 24} more
              </span>
            ) : null}
          </div>
        )}
        {backfill.isSuccess ? (
          <p className="text-[11px] text-emerald-400">
            Backfilled:{" "}
            {Object.entries(backfill.data.written)
              .map(([k, v]) => `${k}=${v}`)
              .join(", ") || "no rows"}
          </p>
        ) : null}
        {backfill.isError ? (
          <p className="text-[11px] text-red-400">
            {backfill.error instanceof Error ? backfill.error.message : "backfill failed"}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

// ── page composition ──────────────────────────────────────────────────────

export function DashboardPage() {
  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6">
      <div className="max-w-[1500px] mx-auto space-y-4">
        <header>
          <h1 className="text-2xl font-semibold">hedge1 — overview</h1>
          <p className="text-xs text-muted-foreground">
            Live picture of the system: account, trades, pipeline, AI activity.
          </p>
        </header>
        <div className="grid gap-4 grid-cols-1 lg:grid-cols-2 xl:grid-cols-3">
          <AccountCard />
          <PipelineCard />
          <TradesCard />
          <LlmCard />
          <EpicsCard />
        </div>
      </div>
    </main>
  );
}
