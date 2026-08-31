// [review:need-review] selfreview-04
// summary: trading result block — win rate, realized P&L, hold time and the
// exit split, with an explicit "no closed trades" state.
import type { Trading } from "@/api/reports";

import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { formatDuration, formatPct, formatSignedMoney } from "./format";

/** How a position left the market. */
const EXIT_LABELS: Readonly<Record<string, string>> = {
  take_profit: "Take profit reached",
  stop_loss: "Stop loss hit",
  other: "Closed at neither level",
};

/**
 * The realized result of the period.
 *
 * With nothing closed the block says so and stops. Rendering a table of
 * zeros would claim the system traded to a flat result; it did not trade to
 * any result at all, and those are different findings.
 */
export function TradingTables({ trading }: { trading: Trading }) {
  if (!trading.has_data) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-muted-foreground">
          No data: not one position closed in this period, so there is no
          result to report. {trading.opened} were opened.
        </p>
        {trading.unpriced_closes === 0 ? null : (
          <p className="text-xs text-destructive">
            {trading.unpriced_closes} closed without a closing price and could
            not be valued.
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        {trading.closed} closed · {trading.wins} won · {trading.losses} lost ·{" "}
        {trading.flat} flat · {formatPct(trading.win_rate_pct)} win rate ·{" "}
        {formatDuration(trading.avg_hold_ms)} average hold
      </p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Result</TableHead>
            <TableHead className="text-right">Value</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <TableRow>
            <TableCell className="text-xs">Realized P&amp;L</TableCell>
            <TableCell className="text-right font-mono">
              {formatSignedMoney(trading.realized_pnl)}
            </TableCell>
          </TableRow>
          <TableRow>
            <TableCell className="text-xs">Gross profit</TableCell>
            <TableCell className="text-right font-mono">
              {formatSignedMoney(trading.gross_profit)}
            </TableCell>
          </TableRow>
          <TableRow>
            <TableCell className="text-xs">Gross loss</TableCell>
            <TableCell className="text-right font-mono">
              {formatSignedMoney(trading.gross_loss)}
            </TableCell>
          </TableRow>
          <TableRow>
            <TableCell className="text-xs">Longest hold</TableCell>
            <TableCell className="text-right font-mono">
              {formatDuration(trading.max_hold_ms)}
            </TableCell>
          </TableRow>
        </TableBody>
      </Table>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Exit</TableHead>
            <TableHead className="text-right">Positions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {trading.by_exit.map(row => (
            <TableRow key={row.kind}>
              <TableCell className="text-xs">
                {EXIT_LABELS[row.kind] ?? row.kind}
              </TableCell>
              <TableCell className="text-right font-mono">{row.count}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {trading.unpriced_closes === 0 ? null : (
        <p className="text-xs text-destructive">
          {trading.unpriced_closes} positions closed without a closing price and
          are in none of the numbers above.
        </p>
      )}
    </div>
  );
}
