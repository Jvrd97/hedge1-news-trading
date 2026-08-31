// [review:need-review] selfreview-04
// summary: stage-1 against stage-2 — the counters, then the individual cases
// with asset, run and both sides.
import type { Divergence } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

/** What each disagreement between the two analysis stages is. */
const DIVERGENCE_LABELS: Readonly<Record<string, string>> = {
  dropped: "Stage 2 dropped a direction",
  invented: "Stage 2 direction nobody proposed",
  flipped: "Stage 2 reversed stage 1",
};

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
export function DivergenceTable({ divergence }: { divergence: Divergence }) {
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
