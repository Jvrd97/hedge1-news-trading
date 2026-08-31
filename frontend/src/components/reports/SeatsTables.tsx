// [review:need-review] selfreview-04
// summary: consilium seats block — one row per seat with its vetoes,
// concessions and confidence bands, plus what a concession means.
import type { Seats } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatPct } from "./format";

function formatConfidence(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(0)}%`;
}

/**
 * The consilium seen from its seats.
 *
 * The concession column needs its definition next to it or it is a number
 * nobody can interpret, so the rule is stated under the table rather than
 * living only in the backend's docstring.
 */
export function SeatsTables({ seats }: { seats: Seats }) {
  if (seats.by_seat.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No seat voted in this period.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {seats.verdicts} verdicts across {seats.syntheses} syntheses
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Seat</TableHead>
            <TableHead className="text-right">Verdicts</TableHead>
            <TableHead className="text-right">Vetoes</TableHead>
            <TableHead className="text-right">Voted a direction</TableHead>
            <TableHead className="text-right">Abstained</TableHead>
            <TableHead className="text-right">Conceded</TableHead>
            <TableHead className="text-right">Confidence</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {seats.by_seat.map(seat => (
            <TableRow key={seat.seat}>
              <TableCell className="font-mono text-xs">{seat.seat}</TableCell>
              <TableCell className="text-right font-mono">{seat.verdicts}</TableCell>
              <TableCell className="text-right font-mono">
                {seat.vetoes} ({formatPct(seat.veto_pct)})
              </TableCell>
              <TableCell className="text-right font-mono">{seat.directional}</TableCell>
              <TableCell className="text-right font-mono">{seat.abstentions}</TableCell>
              <TableCell className="text-right font-mono">
                {seat.concessions} ({formatPct(seat.concession_pct)})
              </TableCell>
              <TableCell className="text-right font-mono">
                {formatConfidence(seat.avg_confidence)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Confidence band</TableHead>
            {seats.by_seat.map(seat => (
              <TableHead key={seat.seat} className="text-right">
                {seat.seat}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {seats.bucket_labels.map((label, index) => (
            <TableRow key={label}>
              <TableCell className="font-mono text-xs">{label}</TableCell>
              {seats.by_seat.map(seat => (
                <TableCell key={seat.seat} className="text-right font-mono">
                  {seat.confidence_buckets[index]?.count ?? 0}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <p className="text-xs text-muted-foreground">
        A concession is one synthesis in which a seat named exactly one
        tradeable direction in its own turns and then did not vote for it. The
        match reads the transcript, not the seat's intent, so the count is an
        upper bound: "at most this often", never an exact number. The
        percentage is of that seat's abstentions.
      </p>
    </div>
  );
}
