// [review:need-review] selfreview-04
// summary: decision tags as a table — what the aggregator concluded, and
// whether that tag means the trade was refused or went ahead.
import type { ReasonCount } from "@/api/reports";

import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { labelFor, REASON_LABELS } from "./labels";

/** Tags that mean a trade was refused. The other two mean it went ahead. */
const REFUSING_REASONS = new Set([
  "veto",
  "scatter",
  "no_votes",
  "prices_missing",
]);

/** Decision tags from the consilium's aggregation rule, refusals first. */
export function RefusalsTable({ byReason }: { byReason: ReasonCount[] }) {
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
        {byReason.map(row => (
          <TableRow key={row.reason}>
            <TableCell>{labelFor(REASON_LABELS, row.reason)}</TableCell>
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
