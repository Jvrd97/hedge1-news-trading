// [review:need-review] selfreview-04
// summary: how long the period took — the run headline, per-stage durations,
// and the slowest individual calls.
import type { Speed } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatMs } from "./format";

/** The two stages that record a duration of their own. */
const LATENCY_STAGE_LABELS: Readonly<Record<string, string>> = {
  classification: "Classification",
  synthesis: "Synthesis",
};

/**
 * How long the period took. A run still in flight is counted and left untimed;
 * per-stage durations come from the two tables that keep a clock.
 */
export function SpeedTables({ speed }: { speed: Speed }) {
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
