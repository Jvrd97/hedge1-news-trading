// [review:need-review] selfreview-04
// summary: what the period cost — the headline unit prices, then the split by
// stage and by model.
import type { Cost } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatMoney } from "./format";

/** Where the money went, by the decision tag the pipeline stamps. */
const COST_STAGE_LABELS: Readonly<Record<string, string>> = {
  filter: "Relevance filter",
  classifier: "Classifier (stage 1)",
  consilium: "Consilium (stage 3)",
  other: "Unrecognised tag",
};

/** The backend quantizes money to six decimals; this is its zero. */
const ZERO_MONEY = "0.000000";

/**
 * What the period cost. The ledger is `llm_calls` alone: the other two places
 * a price is stored hold copies of the same spend.
 */
export function CostTables({ cost }: { cost: Cost }) {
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
      {cost.unattributed_usd === ZERO_MONEY ? null : (
        <p className="text-xs text-muted-foreground">
          {formatMoney(cost.unattributed_usd)} of that is on calls with no run
          stamp — inside the total, outside the per-run split.
        </p>
      )}
    </div>
  );
}
