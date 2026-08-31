// [review:need-review] selfreview-04
// summary: reliability block — runs and trades per status, then every failure
// with the text the system recorded about it.
import type { Reliability, StatusCount } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatMoment, formatPct } from "./format";

/** Orchestrator run states, as the operator reads them. */
const RUN_STATUS_LABELS: Readonly<Record<string, string>> = {
  running: "Still running",
  completed: "Completed",
  failed: "Failed",
  other: "Unrecognised state",
};

/** Trade FSM states. PENDING and SENT never resolved either way. */
const TRADE_STATUS_LABELS: Readonly<Record<string, string>> = {
  PENDING: "Pending",
  SENT: "Sent to broker",
  CONFIRMED: "Confirmed",
  FAILED: "Refused",
};

/** The backend's bucket for a failure whose cause was never written down. */
const UNRECORDED_FAILURE = "unrecorded";

/** One state-machine's states and how many rows sat in each. */
function StatusTable({
  heading,
  labels,
  rows,
}: {
  heading: string;
  labels: Readonly<Record<string, string>>;
  rows: StatusCount[];
}) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{heading}</TableHead>
          <TableHead className="text-right">Count</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map(row => (
          <TableRow key={row.status}>
            <TableCell className="text-xs">
              {labels[row.status] ?? row.status}
            </TableCell>
            <TableCell className="text-right font-mono">{row.count}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/**
 * What broke, and what it said.
 *
 * The counters answer "how much"; the two lists below them answer "what" —
 * which is the only form in which a failure can be acted on. A failure the
 * executor recorded no reason for says so in those words rather than showing
 * an empty cell that reads like a rendering bug.
 */
export function ReliabilityTables({ reliability }: { reliability: Reliability }) {
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {reliability.runs} runs ({formatPct(reliability.run_failure_rate_pct)} failed) ·{" "}
        {reliability.intents} intents · {reliability.trades} execution attempts (
        {formatPct(reliability.failure_rate_pct)} refused) ·{" "}
        {reliability.unresolved_trades} unresolved ·{" "}
        {reliability.intents_without_trade} never sent
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <StatusTable
          heading="Run outcome"
          labels={RUN_STATUS_LABELS}
          rows={reliability.by_status}
        />
        <StatusTable
          heading="Execution outcome"
          labels={TRADE_STATUS_LABELS}
          rows={reliability.by_trade_status}
        />
      </div>

      {reliability.by_failure.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No execution was refused in this period.
        </p>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Why the broker refused</TableHead>
              <TableHead className="text-right">Count</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {reliability.by_failure.map(row => (
              <TableRow key={row.reason}>
                <TableCell className="text-xs">
                  {row.reason === UNRECORDED_FAILURE ? (
                    <span className="text-muted-foreground">
                      No reason recorded — the executor wrote none
                    </span>
                  ) : (
                    row.reason
                  )}
                </TableCell>
                <TableCell className="text-right font-mono">{row.count}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {reliability.failures.length === 0 ? null : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Refused trade</TableHead>
              <TableHead>Asset</TableHead>
              <TableHead>When</TableHead>
              <TableHead>Reason</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {reliability.failures.map(failure => (
              <TableRow key={failure.trade_id}>
                <TableCell className="font-mono text-xs">
                  #{failure.trade_id} · intent #{failure.intent_id}
                </TableCell>
                <TableCell className="font-mono text-xs">{failure.asset}</TableCell>
                <TableCell className="text-xs">
                  {formatMoment(failure.created_at)}
                </TableCell>
                <TableCell className="text-xs">
                  {failure.reason ?? (
                    <span className="text-muted-foreground">not recorded</span>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {reliability.failed_runs.length === 0 ? null : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Failed run</TableHead>
              <TableHead>Started</TableHead>
              <TableHead>Error</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {reliability.failed_runs.map(run => (
              <TableRow key={run.run_id}>
                <TableCell className="font-mono text-xs">#{run.run_id}</TableCell>
                <TableCell className="text-xs">{formatMoment(run.started_at)}</TableCell>
                <TableCell className="text-xs">
                  {run.error ?? (
                    <span className="text-muted-foreground">not recorded</span>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {reliability.truncated ? (
        <p className="text-xs text-muted-foreground">
          The lists above were cut; the counters cover every failure.
        </p>
      ) : null}
    </div>
  );
}
