// [review:need-review] selfreview-04
// summary: the loss funnel as a table — one row per stage, with the share of
// the previous stage that survived into it.
import type { FunnelStage } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatPct } from "./format";

/** Stage labels for the funnel; the backend supplies the order and the keys. */
const STAGE_LABELS: Readonly<Record<string, string>> = {
  news: "News ingested",
  relevant: "Relevant to an asset",
  syntheses: "Syntheses produced",
  signals: "Signals emitted",
  intents: "Intents approved",
  executed: "Trades executed",
};

/**
 * The loss funnel. The number worth reading is not any single stage but the
 * drop between two neighbours — that is where the system spent work and got
 * nothing back.
 */
export function FunnelTable({ funnel }: { funnel: FunnelStage[] }) {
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
        {funnel.map(stage => (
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
