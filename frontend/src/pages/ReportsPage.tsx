// [review:need-review] selfreview-03
// summary: Reports tab — the stored reports and the six metric groups of the
// selected one: funnel, refusals, stage divergence, duplicates, money, speed.
import { useState } from "react";

import {
  useCollectReport,
  useReportQuery,
  useReportsQuery,
  type CollectReportArgs,
  type Cost,
  type Divergence,
  type Duplicates,
  type Report,
  type ReportSummary,
  type Speed,
} from "@/api/reports";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const MS_PER_DAY = 24 * 60 * 60 * 1000;

/** A custom window longer than this is reported as a weekly shape. */
const DAILY_SHAPE_MAX_MS = MS_PER_DAY;

/** How far back the "last 7 days" preset reaches. */
const RECENT_WINDOW_DAYS = 7;

/** Stage labels for the funnel; the backend supplies the order and the keys. */
const STAGE_LABELS: Readonly<Record<string, string>> = {
  news: "News ingested",
  relevant: "Relevant to an asset",
  syntheses: "Syntheses produced",
  signals: "Signals emitted",
  intents: "Intents approved",
  executed: "Trades executed",
};

/** What each aggregator tag means, in the order the backend returns them. */
const REASON_LABELS: Readonly<Record<string, string>> = {
  veto: "Critic veto",
  scatter: "Votes cast, no majority",
  no_votes: "Every seat abstained",
  prices_missing: "Majority, but no price levels",
  unanimous: "Unanimous",
  majority: "Majority",
  unrecorded: "No tag recorded",
};

/** Tags that mean a trade was refused. The other two mean it went ahead. */
const REFUSING_REASONS = new Set([
  "veto",
  "scatter",
  "no_votes",
  "prices_missing",
]);

/** What each disagreement between the two analysis stages is. */
const DIVERGENCE_LABELS: Readonly<Record<string, string>> = {
  dropped: "Stage 2 dropped a direction",
  invented: "Stage 2 direction nobody proposed",
  flipped: "Stage 2 reversed stage 1",
};

/** Where the money went, by the decision tag the pipeline stamps. */
const COST_STAGE_LABELS: Readonly<Record<string, string>> = {
  filter: "Relevance filter",
  classifier: "Classifier (stage 1)",
  consilium: "Consilium (stage 3)",
  other: "Unrecognised tag",
};

/** The two stages that record a duration of their own. */
const LATENCY_STAGE_LABELS: Readonly<Record<string, string>> = {
  classification: "Classification",
  synthesis: "Synthesis",
};

const MS_PER_SECOND = 1000;

/** Below this a duration reads better in milliseconds than in seconds. */
const SECONDS_THRESHOLD_MS = MS_PER_SECOND;

function formatMs(value: number | null): string {
  if (value === null) return "—";
  return value < SECONDS_THRESHOLD_MS
    ? `${value} ms`
    : `${(value / MS_PER_SECOND).toFixed(1)} s`;
}

/**
 * Money arrives as a fixed-scale decimal string. Trailing zeros are trimmed as
 * text — parsing it into a float to print it is how "0.000001" becomes "1e-6".
 */
function formatMoney(value: string | null): string {
  if (value === null) return "—";
  const trimmed = value.includes(".")
    ? value.replace(/0+$/, "").replace(/\.$/, "")
    : value;
  return `$${trimmed}`;
}

function startOfLocalDay(date: Date): Date {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

/** Previous calendar day, local midnight to local midnight. */
function yesterdayWindow(now: Date): [Date, Date] {
  const todayStart = startOfLocalDay(now);
  return [new Date(todayStart.getTime() - MS_PER_DAY), todayStart];
}

/** The trailing seven days, ending now — the same shape a scheduled run uses. */
function recentWindow(now: Date): [Date, Date] {
  return [new Date(now.getTime() - RECENT_WINDOW_DAYS * MS_PER_DAY), now];
}

/**
 * A pair of `<input type="date">` values as a window. The end date is
 * inclusive: picking the same day twice reports on that whole day.
 */
function customWindow(from: string, to: string): [Date, Date] | null {
  if (!from || !to) return null;
  const start = new Date(`${from}T00:00:00`);
  const end = new Date(`${to}T00:00:00`);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return null;
  const endExclusive = new Date(end.getTime() + MS_PER_DAY);
  return endExclusive <= start ? null : [start, endExclusive];
}

function toArgs([start, end]: [Date, Date]): CollectReportArgs {
  return {
    report_type:
      end.getTime() - start.getTime() <= DAILY_SHAPE_MAX_MS ? "daily" : "weekly",
    period_start: start.toISOString(),
    period_end: end.toISOString(),
  };
}

function formatMoment(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleString();
}

function formatPeriod(report: ReportSummary): string {
  return `${formatMoment(report.period_start)} → ${formatMoment(report.period_end)}`;
}

function formatPct(value: number | null): string {
  return value === null ? "—" : `${value.toFixed(1)}%`;
}

/**
 * The loss funnel. The number worth reading is not any single stage but the
 * drop between two neighbours — that is where the system spent work and got
 * nothing back.
 */
function FunnelTable({ report }: { report: Report }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Stage</TableHead>
          <TableHead className="text-right">Count</TableHead>
          <TableHead className="text-right">Kept from previous</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {report.metrics.funnel.map(stage => (
          <TableRow key={stage.stage}>
            <TableCell>{STAGE_LABELS[stage.stage] ?? stage.stage}</TableCell>
            <TableCell className="text-right font-mono">{stage.count}</TableCell>
            <TableCell className="text-right font-mono text-muted-foreground">
              {formatPct(stage.kept_pct)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** Decision tags from the consilium's aggregation rule, refusals first. */
function RefusalsTable({ report }: { report: Report }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Reason</TableHead>
          <TableHead>Outcome</TableHead>
          <TableHead className="text-right">Count</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {report.metrics.refusals.by_reason.map(row => (
          <TableRow key={row.reason}>
            <TableCell>{REASON_LABELS[row.reason] ?? row.reason}</TableCell>
            <TableCell>
              <Badge
                variant={REFUSING_REASONS.has(row.reason) ? "destructive" : "secondary"}
              >
                {REFUSING_REASONS.has(row.reason) ? "refused" : "went ahead"}
              </Badge>
            </TableCell>
            <TableCell className="text-right font-mono">{row.count}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** A group missing from an older report is "not collected then", not "empty". */
function NotCollected() {
  return (
    <p className="text-sm text-muted-foreground">
      Collected before this group existed. Collect the period again to fill it in.
    </p>
  );
}

/** One stage-1 direction tally, rendered as "BUY×2, SELL×1". */
function formatStage1(stage1: { direction: string; count: number }[]): string {
  return stage1.length === 0
    ? "nothing"
    : stage1.map(entry => `${entry.direction}×${entry.count}`).join(", ");
}

/**
 * Where the two analysis stages contradicted each other. The counters say how
 * often; the case rows say on what — asset, run, and both directions — because
 * a count of seven disagreements cannot be looked into.
 */
function DivergenceTable({ divergence }: { divergence: Divergence }) {
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {divergence.compared} syntheses compared · {divergence.agreed} agreed ·{" "}
        {divergence.by_kind
          .map(row => `${DIVERGENCE_LABELS[row.kind] ?? row.kind}: ${row.count}`)
          .join(" · ")}
      </p>
      {divergence.cases.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          The two stages agreed on every asset in this period.
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Asset</TableHead>
              <TableHead className="text-right">Run</TableHead>
              <TableHead>Stage 1</TableHead>
              <TableHead>Stage 2</TableHead>
              <TableHead>Divergence</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {divergence.cases.map(row => (
              <TableRow key={row.synthesis_id}>
                <TableCell className="font-mono text-xs">{row.asset}</TableCell>
                <TableCell className="text-right font-mono text-xs">
                  #{row.run_id}
                </TableCell>
                <TableCell className="font-mono text-xs">
                  {formatStage1(row.stage1)}
                </TableCell>
                <TableCell className="font-mono text-xs">{row.stage2}</TableCell>
                <TableCell className="text-xs">
                  {DIVERGENCE_LABELS[row.kind] ?? row.kind}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {divergence.truncated ? (
        <p className="text-xs text-muted-foreground">
          Only the first {divergence.cases.length} cases are listed; the counters
          above cover them all.
        </p>
      ) : null}
    </div>
  );
}

/**
 * Articles against distinguishable stories. Ingestion deduplicates on the URL
 * alone, so eight outlets retelling one filing arrive as eight facts and the
 * consilium reads them as eight confirmations.
 */
function DuplicatesTable({ duplicates }: { duplicates: Duplicates }) {
  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        {duplicates.news} articles · {duplicates.stories} distinguishable stories ·{" "}
        {duplicates.duplicates} retellings ({formatPct(duplicates.duplicate_pct)}) ·
        same source and asset within {duplicates.window_minutes} min
      </p>
      {duplicates.clusters.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Every article in this period stands on its own.
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Source</TableHead>
              <TableHead>Asset</TableHead>
              <TableHead className="text-right">Articles</TableHead>
              <TableHead>First published</TableHead>
              <TableHead>Sample headline</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {duplicates.clusters.map(cluster => (
              <TableRow key={`${cluster.source}-${cluster.asset}-${cluster.first_published_at}`}>
                <TableCell className="text-xs">{cluster.source}</TableCell>
                <TableCell className="font-mono text-xs">{cluster.asset}</TableCell>
                <TableCell className="text-right font-mono">{cluster.size}</TableCell>
                <TableCell className="text-xs">
                  {formatMoment(cluster.first_published_at)}
                </TableCell>
                <TableCell className="text-xs">{cluster.sample_title}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}

/**
 * What the period cost. The ledger is `llm_calls` alone: the other two places
 * a price is stored hold copies of the same spend.
 */
function CostTables({ cost }: { cost: Cost }) {
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {formatMoney(cost.total_usd)} over {cost.calls} calls ·{" "}
        {formatMoney(cost.per_run_usd)} per run · {formatMoney(cost.per_signal_usd)} per
        signal · {formatMoney(cost.per_trade_usd)} per executed trade
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Stage</TableHead>
            <TableHead className="text-right">Calls</TableHead>
            <TableHead className="text-right">Spend</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {cost.by_stage.map(bucket => (
            <TableRow key={bucket.key}>
              <TableCell className="text-xs">
                {COST_STAGE_LABELS[bucket.key] ?? bucket.key}
              </TableCell>
              <TableCell className="text-right font-mono">{bucket.calls}</TableCell>
              <TableCell className="text-right font-mono">
                {formatMoney(bucket.cost_usd)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {cost.by_model.length === 0 ? null : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Model</TableHead>
              <TableHead className="text-right">Calls</TableHead>
              <TableHead className="text-right">Spend</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {cost.by_model.map(bucket => (
              <TableRow key={bucket.key}>
                <TableCell className="font-mono text-xs">{bucket.key}</TableCell>
                <TableCell className="text-right font-mono">{bucket.calls}</TableCell>
                <TableCell className="text-right font-mono">
                  {formatMoney(bucket.cost_usd)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {cost.unattributed_usd === "0.000000" ? null : (
        <p className="text-xs text-muted-foreground">
          {formatMoney(cost.unattributed_usd)} of that is on calls with no run
          stamp — inside the total, outside the per-run split.
        </p>
      )}
    </div>
  );
}

/**
 * How long the period took. A run still in flight is counted and left untimed;
 * per-stage durations come from the two tables that keep a clock.
 */
function SpeedTables({ speed }: { speed: Speed }) {
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {speed.runs} runs · {speed.finished_runs} finished · {speed.unfinished_runs}{" "}
        still in flight · {formatMs(speed.avg_run_ms)} average ·{" "}
        {formatMs(speed.max_run_ms)} worst
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Stage</TableHead>
            <TableHead className="text-right">Calls</TableHead>
            <TableHead className="text-right">Average</TableHead>
            <TableHead className="text-right">Worst</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {speed.by_stage.map(stage => (
            <TableRow key={stage.stage}>
              <TableCell className="text-xs">
                {LATENCY_STAGE_LABELS[stage.stage] ?? stage.stage}
              </TableCell>
              <TableCell className="text-right font-mono">{stage.calls}</TableCell>
              <TableCell className="text-right font-mono">
                {formatMs(stage.avg_ms)}
              </TableCell>
              <TableCell className="text-right font-mono">
                {formatMs(stage.max_ms)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {speed.slowest_calls.length === 0 ? null : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Slowest call</TableHead>
              <TableHead>Subject</TableHead>
              <TableHead>Model</TableHead>
              <TableHead className="text-right">Took</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {speed.slowest_calls.map(call => (
              <TableRow key={`${call.stage}-${call.created_at}-${call.latency_ms}`}>
                <TableCell className="text-xs">
                  {LATENCY_STAGE_LABELS[call.stage] ?? call.stage}
                </TableCell>
                <TableCell className="font-mono text-xs">
                  {call.asset ?? "—"}
                  {call.run_id === null ? "" : ` · run #${call.run_id}`}
                  {call.news_id === null ? "" : ` · news #${call.news_id}`}
                </TableCell>
                <TableCell className="font-mono text-xs">{call.model}</TableCell>
                <TableCell className="text-right font-mono">
                  {formatMs(call.latency_ms)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  );
}

function ReportDetail({ reportId }: { reportId: number }) {
  const { data, isLoading, isError, error } = useReportQuery(reportId);

  if (isLoading || !data) {
    return (
      <Card>
        <CardContent className="pt-6">
          <p className="text-sm text-muted-foreground">
            {isError
              ? `Failed to load: ${error instanceof Error ? error.message : "unknown error"}`
              : "Loading…"}
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">Report #{data.id}</CardTitle>
          <Badge variant={data.metrics.has_data ? "success" : "secondary"}>
            {data.metrics.has_data ? data.report_type : "no data"}
          </Badge>
        </div>
        <CardDescription className="text-xs">
          {formatPeriod(data)} · collected {formatMoment(data.created_at)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {data.metrics.has_data ? null : (
          <p className="text-sm text-muted-foreground">
            Nothing ran in this window — every counter below is zero. That is an
            answer, not a failure.
          </p>
        )}
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Loss funnel</h3>
          <FunnelTable report={data} />
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Decision reasons</h3>
          <RefusalsTable report={data} />
          <p className="text-xs text-muted-foreground">
            Seats that raised a veto: {data.metrics.refusals.veto_verdicts}
          </p>
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Stage divergence</h3>
          {data.metrics.divergence === undefined ? (
            <NotCollected />
          ) : (
            <DivergenceTable divergence={data.metrics.divergence} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Duplicate stories</h3>
          {data.metrics.duplicates === undefined ? (
            <NotCollected />
          ) : (
            <DuplicatesTable duplicates={data.metrics.duplicates} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Money</h3>
          {data.metrics.cost === undefined ? (
            <NotCollected />
          ) : (
            <CostTables cost={data.metrics.cost} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Speed</h3>
          {data.metrics.speed === undefined ? (
            <NotCollected />
          ) : (
            <SpeedTables speed={data.metrics.speed} />
          )}
        </section>
        {data.narrative === null ? null : (
          <section className="space-y-2">
            <h3 className="text-sm font-medium">Narrative</h3>
            <p className="text-sm whitespace-pre-wrap">{data.narrative}</p>
          </section>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * Manual collection. The three windows are computed here, in the operator's
 * own time zone, and sent as explicit instants — the backend takes a window,
 * not a preset name, so "yesterday" never means two different things.
 */
function CollectCard({ onCollected }: { onCollected: (id: number) => void }) {
  const collect = useCollectReport();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");

  const custom = customWindow(from, to);
  const run = (window: [Date, Date]) =>
    collect.mutate(toArgs(window), { onSuccess: report => onCollected(report.id) });

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Collect a report</CardTitle>
        <CardDescription className="text-xs">
          Runs the metrics over a window and stores the result. A window in
          which nothing happened still produces a report.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            disabled={collect.isPending}
            onClick={() => run(yesterdayWindow(new Date()))}
          >
            Yesterday
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={collect.isPending}
            onClick={() => run(recentWindow(new Date()))}
          >
            Last {RECENT_WINDOW_DAYS} days
          </Button>
        </div>
        <div className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <div className="space-y-1">
            <Label htmlFor="report-from" className="text-xs">
              From
            </Label>
            <Input
              id="report-from"
              type="date"
              value={from}
              className="text-xs"
              onChange={e => setFrom(e.target.value)}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="report-to" className="text-xs">
              To (inclusive)
            </Label>
            <Input
              id="report-to"
              type="date"
              value={to}
              className="text-xs"
              onChange={e => setTo(e.target.value)}
            />
          </div>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={collect.isPending || custom === null}
            onClick={() => custom && run(custom)}
          >
            {collect.isPending ? "Collecting…" : "Collect range"}
          </Button>
        </div>
        {collect.isError ? (
          <p className="text-destructive text-xs">
            {collect.error instanceof Error ? collect.error.message : "Collection failed"}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function ReportsList({
  reports,
  selectedId,
  onSelect,
}: {
  reports: ReportSummary[];
  selectedId: number | null;
  onSelect: (id: number) => void;
}) {
  if (reports.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No reports yet. Collect one above, or wait for the evening run.
      </p>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Period</TableHead>
          <TableHead>Type</TableHead>
          <TableHead>Collected</TableHead>
          <TableHead />
        </TableRow>
      </TableHeader>
      <TableBody>
        {reports.map(report => (
          <TableRow
            key={report.id}
            data-state={report.id === selectedId ? "selected" : undefined}
          >
            <TableCell className="text-xs">{formatPeriod(report)}</TableCell>
            <TableCell className="text-xs">{report.report_type}</TableCell>
            <TableCell className="text-xs">{formatMoment(report.created_at)}</TableCell>
            <TableCell className="text-right">
              <Button
                type="button"
                size="sm"
                variant={report.id === selectedId ? "secondary" : "ghost"}
                onClick={() => onSelect(report.id)}
              >
                Open
              </Button>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** The Reports tab: what the system did, period by period. */
export function ReportsPage() {
  const { data, isLoading, isError, error } = useReportsQuery();
  const [selectedId, setSelectedId] = useState<number | null>(null);

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <div className="w-full max-w-5xl mx-auto space-y-4">
        <CollectCard onCollected={setSelectedId} />
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">Reports</CardTitle>
            <CardDescription className="text-xs">
              Newest first. Each row is one collected period.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {isLoading || !data ? (
              <p className="text-sm text-muted-foreground">
                {isError
                  ? `Failed to load: ${error instanceof Error ? error.message : "unknown error"}`
                  : "Loading…"}
              </p>
            ) : (
              <ReportsList
                reports={data}
                selectedId={selectedId}
                onSelect={setSelectedId}
              />
            )}
          </CardContent>
        </Card>
        {selectedId === null ? null : <ReportDetail reportId={selectedId} />}
      </div>
    </main>
  );
}
