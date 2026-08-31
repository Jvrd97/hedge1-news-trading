// [review:need-review] selfreview-04
// summary: Reports tab — collect a period, list what has been collected, open
// one; every metric block now lives in components/reports.
import { useState } from "react";

import {
  useCollectReport,
  useReportsQuery,
  type CollectReportArgs,
  type ReportSummary,
} from "@/api/reports";
import { formatMoment } from "@/components/reports/format";
import { ReportDetail } from "@/components/reports/ReportDetail";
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

function formatPeriod(report: ReportSummary): string {
  return `${formatMoment(report.period_start)} → ${formatMoment(report.period_end)}`;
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
