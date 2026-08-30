import { useState } from "react";

import { apiFetch } from "@/api/client";
import type { ChartDecision } from "@/api/chart";
import {
  useRunDetailQuery,
  useRunSynthesesQuery,
  useRunsListQuery,
  type RunDetail,
  type RunSummary,
  type RunSynthesis,
} from "@/api/runs";
import { DecisionSidePanel } from "@/components/DecisionSidePanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { copyText } from "@/lib/clipboard";

// How long the copy button shows its result before returning to "Copy run JSON".
const COPY_FEEDBACK_MS = 1500;

function buildChartHref(syn: RunSynthesis): string {
  const params = new URLSearchParams({
    around: String(syn.tick_id),
    synthesis: String(syn.synthesis_id),
  });
  return `#/chart/${encodeURIComponent(syn.asset)}?${params.toString()}`;
}

function SynthesesList({
  runId,
  selectedSynthesisId,
  onSelect,
}: {
  runId: number;
  selectedSynthesisId: number | null;
  onSelect: (synthesisId: number) => void;
}) {
  const { data, isLoading, isError, error } = useRunSynthesesQuery(runId);
  if (isLoading) {
    return <p className="text-xs text-muted-foreground">Loading syntheses…</p>;
  }
  if (isError || !data) {
    return (
      <p className="text-xs text-red-400">
        {error instanceof Error ? error.message : "Failed to load syntheses."}
      </p>
    );
  }
  if (data.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        No asset_synthesis rows for this run.
      </p>
    );
  }
  return (
    <ul className="space-y-1">
      {data.map((syn) => {
        const active = syn.synthesis_id === selectedSynthesisId;
        return (
          <li key={syn.synthesis_id}>
            <div
              role="button"
              tabIndex={0}
              aria-pressed={active}
              aria-label={`Inspect consilium for synthesis ${syn.synthesis_id} (${syn.asset})`}
              onClick={() => onSelect(syn.synthesis_id)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelect(syn.synthesis_id);
                }
              }}
              className={[
                "flex items-center gap-2 text-xs font-mono px-2 py-1 rounded border cursor-pointer transition-colors",
                active
                  ? "border-emerald-700 bg-emerald-950/30"
                  : "border-border bg-card hover:bg-accent",
              ].join(" ")}
            >
              <span className="text-muted-foreground">#{syn.synthesis_id}</span>
              <span className="font-medium">{syn.asset}</span>
              <Badge variant={syn.direction === null ? "secondary" : "success"}>
                {syn.direction ?? "NONE"}
              </Badge>
              <span className="text-muted-foreground">
                {syn.confidence === null
                  ? "—"
                  : Number(syn.confidence).toFixed(2)}
              </span>
              <a
                href={buildChartHref(syn)}
                title="Open chart"
                aria-label={`Open chart for ${syn.asset}`}
                onClick={(e) => e.stopPropagation()}
                className="ml-auto inline-flex items-center justify-center px-2 py-0.5 rounded text-sm hover:bg-accent"
              >
                📈
              </a>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function statusVariant(status: string): "success" | "secondary" | "destructive" {
  if (status === "completed") return "success";
  if (status === "failed") return "destructive";
  return "secondary";
}

function formatLocal(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

function formatDuration(started: string, finished: string | null): string {
  if (!finished) return "running";
  const ms = new Date(finished).getTime() - new Date(started).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rs = s % 60;
  return `${m}m ${String(rs).padStart(2, "0")}s`;
}

function formatPct(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(0)}%`;
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "positive" | "negative";
}) {
  const cls =
    tone === "positive"
      ? "text-emerald-400"
      : tone === "negative"
        ? "text-red-400"
        : "";
  return (
    <div className="rounded border border-border p-2">
      <div className="text-[10px] uppercase text-muted-foreground tracking-wide">
        {label}
      </div>
      <div className={`text-sm font-mono tabular-nums ${cls}`}>{value}</div>
    </div>
  );
}

function RunRow({
  run,
  selected,
  onClick,
}: {
  run: RunSummary;
  selected: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={[
        "w-full grid grid-cols-[1fr_auto_auto_auto] items-center gap-3 px-3 py-2 rounded border text-left text-sm transition-colors",
        selected
          ? "border-emerald-700 bg-emerald-950/30"
          : "border-border bg-card hover:bg-accent",
      ].join(" ")}
    >
      <div className="font-mono truncate">#{run.id}</div>
      <div className="text-xs text-muted-foreground">
        {formatLocal(run.started_at)}
      </div>
      <div className="text-xs text-muted-foreground font-mono">
        {formatDuration(run.started_at, run.finished_at)}
      </div>
      <Badge variant={statusVariant(run.status)}>{run.status}</Badge>
    </button>
  );
}

/**
 * Copies the whole run as one JSON blob: the run row, every synthesis, and
 * each synthesis' full decision chain (news, classifications, consilium turns
 * and verdicts, trade outcome) pulled from the chart endpoint.
 */
function CopyRunJsonButton({ run }: { run: RunDetail }) {
  const [state, setState] = useState<"idle" | "working" | "done" | "failed">(
    "idle",
  );

  const label = {
    idle: "Copy run JSON",
    working: "Collecting…",
    done: "Copied",
    failed: "Failed",
  }[state];

  const handleClick = async () => {
    setState("working");
    try {
      const syntheses = await apiFetch<RunSynthesis[]>(
        `/api/dashboard/runs/${run.id}/syntheses`,
      );
      const decisions = await Promise.all(
        syntheses.map(s =>
          apiFetch<ChartDecision>(
            `/api/dashboard/chart/decision/${s.synthesis_id}`,
          ),
        ),
      );
      await copyText(
        JSON.stringify({ run, syntheses, decisions }, null, 2),
      );
      setState("done");
    } catch {
      setState("failed");
    }
    setTimeout(() => setState("idle"), COPY_FEEDBACK_MS);
  };

  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      className="h-7 px-2 text-xs"
      disabled={state === "working"}
      onClick={handleClick}
    >
      {label}
    </Button>
  );
}

function RunDetailPanel({
  runId,
  selectedSynthesisId,
  onSelectSynthesis,
}: {
  runId: number | null;
  selectedSynthesisId: number | null;
  onSelectSynthesis: (synthesisId: number) => void;
}) {
  const { data, isLoading, isError, error } = useRunDetailQuery(runId);
  if (runId === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Run details</CardTitle>
          <CardDescription className="text-xs">
            Select a run on the left to drill in.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }
  if (isLoading) {
    return (
      <Card>
        <CardContent className="pt-6">
          <p className="text-sm text-muted-foreground">Loading…</p>
        </CardContent>
      </Card>
    );
  }
  if (isError || !data) {
    return (
      <Card>
        <CardContent className="pt-6">
          <p className="text-destructive text-sm">
            Failed to load:{" "}
            {error instanceof Error ? error.message : "unknown error"}
          </p>
        </CardContent>
      </Card>
    );
  }
  const realized = Number(data.realized);
  const cost = Number(data.cost_usd_total);
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base font-mono">Run #{data.id}</CardTitle>
          <div className="flex items-center gap-2">
            <CopyRunJsonButton run={data} />
            <Badge variant={statusVariant(data.status)}>{data.status}</Badge>
          </div>
        </div>
        <CardDescription className="text-xs">
          {formatLocal(data.started_at)} · {formatDuration(data.started_at, data.finished_at)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {data.error ? (
          <div className="rounded border border-red-900/50 bg-red-950/30 p-2">
            <div className="text-[10px] uppercase text-red-400 tracking-wide">
              Error
            </div>
            <pre className="text-xs whitespace-pre-wrap break-words">
              {data.error}
            </pre>
          </div>
        ) : null}

        <div>
          <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
            Pipeline
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <Stat label="News processed" value={String(data.news_count)} />
            <Stat label="LLM calls" value={String(data.llm_calls_count)} />
            <Stat label="Signals" value={String(data.signals_count)} />
            <Stat
              label="LLM cost"
              value={`$${cost.toFixed(4)}`}
            />
          </div>
        </div>

        <div>
          <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
            Execution
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <Stat
              label="Execution rate"
              value={formatPct(data.execution_rate)}
            />
            <Stat
              label="Filled / signals"
              value={`${data.filled} / ${data.signals_count}`}
            />
            <Stat label="Win rate" value={formatPct(data.win_rate)} />
            <Stat
              label="W / L / closed"
              value={`${data.wins} / ${data.losses} / ${data.closed}`}
            />
          </div>
        </div>

        <div>
          <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
            Syntheses · click to inspect the AI consilium
          </div>
          <SynthesesList
            runId={data.id}
            selectedSynthesisId={selectedSynthesisId}
            onSelect={onSelectSynthesis}
          />
        </div>

        <div>
          <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
            P&amp;L
          </div>
          <div className="text-2xl font-semibold tabular-nums">
            <span
              className={
                realized > 0
                  ? "text-emerald-400"
                  : realized < 0
                    ? "text-red-400"
                    : ""
              }
            >
              {realized >= 0 ? "+" : ""}
              {realized.toFixed(2)}
            </span>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export function RunsPage() {
  const { data, isLoading, isError, error } = useRunsListQuery(50, 0);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selectedSynthesisId, setSelectedSynthesisId] = useState<number | null>(
    null,
  );
  const runs = data ?? [];

  const selectRun = (id: number) => {
    setSelectedId(id);
    // Reset the consilium drill-down so we never show a synthesis from a
    // previously-selected run.
    setSelectedSynthesisId(null);
  };

  return (
    <div className="px-6 py-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)] xl:grid-cols-[minmax(0,0.8fr)_minmax(0,1.1fr)_minmax(0,1.3fr)]">
      <Card>
        <CardHeader>
          <CardTitle>Orchestrator runs</CardTitle>
          <CardDescription className="text-xs">
            {isLoading
              ? "Loading…"
              : `${runs.length} most recent runs · click to inspect`}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-1">
          {isError ? (
            <p className="text-destructive text-sm">
              {error instanceof Error ? error.message : "Failed to load runs"}
            </p>
          ) : null}
          {!isLoading && runs.length === 0 ? (
            <p className="text-muted-foreground text-sm">
              No runs yet. Trigger one via Run-now on the Dashboard or wait for cron.
            </p>
          ) : null}
          {runs.map((run) => (
            <RunRow
              key={run.id}
              run={run}
              selected={run.id === selectedId}
              onClick={() => selectRun(run.id)}
            />
          ))}
        </CardContent>
      </Card>
      <RunDetailPanel
        runId={selectedId}
        selectedSynthesisId={selectedSynthesisId}
        onSelectSynthesis={setSelectedSynthesisId}
      />
      {/* Consilium chat / verdicts / prompts for the picked synthesis. On lg
          it wraps full-width beneath the two columns; on xl it gets its own
          third column. */}
      <div className="lg:col-span-2 xl:col-span-1">
        <DecisionSidePanel
          synthesisId={selectedSynthesisId}
          emptyHint="Pick a synthesis above to see the AI consilium chat — every model's turns, prompts, inputs, and final verdicts."
        />
      </div>
    </div>
  );
}
