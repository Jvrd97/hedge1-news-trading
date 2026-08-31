// [review:need-review] selfreview-04
// summary: articles against distinguishable stories, and the clusters the
// window folded together.
import type { Duplicates } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatMoment, formatPct } from "./format";

/**
 * Articles against distinguishable stories. Ingestion deduplicates on the URL
 * alone, so eight outlets retelling one filing arrive as eight facts and the
 * consilium reads them as eight confirmations.
 */
export function DuplicatesTable({ duplicates }: { duplicates: Duplicates }) {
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
              <TableRow
                key={`${cluster.source}-${cluster.asset}-${cluster.first_published_at}`}
              >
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
