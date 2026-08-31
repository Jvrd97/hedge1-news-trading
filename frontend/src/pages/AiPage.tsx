// [review:need-review] run11-09-filter-impact-score
// summary: borderline caption names impact, the score the gate now compares
import { useState } from "react";

import {
  useLlmCallsQuery,
  useLlmStatsQuery,
  type LlmPeriod,
  type LlmPeriodStats,
} from "@/api/llm";
import { usePipelineProgressQuery } from "@/api/signals";
import { LlmDrillDownTable } from "@/components/LlmDrillDownTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

const PERIODS: { value: LlmPeriod; label: string }[] = [
  { value: "24h", label: "24h" },
  { value: "7d", label: "7d" },
  { value: "30d", label: "30d" },
  { value: "all", label: "All" },
];

const PAGE_SIZE = 100;

function fmtConfidence(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

/** Today's metered spend against the daily cap. */
function BudgetBar({ stats }: { stats: LlmPeriodStats }) {
  const spent = Number(stats.spent_today_usd);
  const limit = Number(stats.daily_budget_usd);
  const pct = limit > 0 ? Math.min(100, (spent / limit) * 100) : 0;
  // Amber from three quarters: past that a long tick can exhaust the rest.
  const tone =
    pct >= 100 ? "bg-destructive" : pct >= 75 ? "bg-amber-500" : "bg-emerald-500";
  return (
    <div className="rounded border border-border bg-card/30 p-4">
      <div className="flex items-baseline justify-between">
        <p className="text-xs text-muted-foreground">Daily LLM budget</p>
        <p className="font-mono text-xs">
          ${spent.toFixed(4)} / ${limit.toFixed(2)}
        </p>
      </div>
      <div className="mt-2 h-2 w-full overflow-hidden rounded bg-muted">
        <div className={`h-full ${tone}`} style={{ width: `${pct}%` }} />
      </div>
      <p className="mt-1 text-[10px] text-muted-foreground">
        {pct >= 100
          ? "Cap reached — the next tick will refuse paid calls."
          : `${(100 - pct).toFixed(0)}% left today. Claude CLI seats bill the subscription and are not counted here.`}
      </p>
    </div>
  );
}

function SummaryBlock({ stats }: { stats: LlmPeriodStats }) {
  const decisions = Object.entries(stats.decision_counts);
  return (
    <div className="grid gap-4 sm:grid-cols-3 rounded border border-border bg-card/30 p-4">
      <div>
        <p className="text-xs text-muted-foreground">Total calls</p>
        <p className="text-2xl font-mono">{stats.total_calls}</p>
        <div className="mt-2 flex flex-wrap gap-1">
          {decisions.length > 0 ? (
            decisions.map(([decision, count]) => (
              <Badge key={decision} variant="secondary">
                {decision}: {count}
              </Badge>
            ))
          ) : (
            <span className="text-xs text-muted-foreground">no calls</span>
          )}
        </div>
      </div>
      <div>
        <p className="text-xs text-muted-foreground">
          Filter confidence (min / avg / max)
        </p>
        <p className="text-lg font-mono">
          {fmtConfidence(stats.qwen_confidence_min)} /{" "}
          {fmtConfidence(stats.qwen_confidence_avg)} /{" "}
          {fmtConfidence(stats.qwen_confidence_max)}
        </p>
      </div>
      <div>
        <p className="text-xs text-muted-foreground">Borderline calls</p>
        <p className="text-2xl font-mono">{stats.borderline_count}</p>
        <p className="text-xs text-muted-foreground">
          impact within ±0.05 of the relevance threshold
        </p>
      </div>
    </div>
  );
}

export function AiPage() {
  const [period, setPeriod] = useState<LlmPeriod>("24h");
  const [limit, setLimit] = useState(PAGE_SIZE);

  const { data: progress } = usePipelineProgressQuery();
  const runActive = progress?.running ?? false;

  const {
    data: calls,
    isLoading,
    isError,
    dataUpdatedAt,
  } = useLlmCallsQuery(period, limit, runActive);
  const { data: stats } = useLlmStatsQuery(period, runActive);

  // Changing the window resets paging back to the first page.
  const changePeriod = (next: LlmPeriod) => {
    setPeriod(next);
    setLimit(PAGE_SIZE);
  };

  const statusBadge = () => {
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{calls?.length ?? 0} calls</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;
  const canLoadMore = (calls?.length ?? 0) >= limit;

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-6xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — AI</CardTitle>
            <div className="flex items-center gap-2">
              {statusBadge()}
              <div className="flex items-center gap-1">
                {PERIODS.map((p) => (
                  <Button
                    key={p.value}
                    size="sm"
                    variant={period === p.value ? "default" : "outline"}
                    onClick={() => changePeriod(p.value)}
                  >
                    {p.label}
                  </Button>
                ))}
              </div>
            </div>
          </div>
          <CardDescription>
            LLM calls timeline ·{" "}
            {runActive
              ? "run active — polling every 3s"
              : "auto-refreshes every 15s"}
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {stats ? (
            <>
              <BudgetBar stats={stats} />
              <SummaryBlock stats={stats} />
            </>
          ) : null}
          <LlmDrillDownTable calls={calls ?? []} />
          {canLoadMore ? (
            <div className="flex justify-center">
              <Button
                size="sm"
                variant="outline"
                onClick={() => setLimit((l) => l + PAGE_SIZE)}
              >
                Load more
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>
    </main>
  );
}
