import type { Trade } from "@/api/trades";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { DirectionBadge } from "./DirectionBadge";
import { StatusBadge } from "./StatusBadge";

interface TradesTableProps {
  items: Trade[];
}

function formatUtc(iso: string): string {
  // Trades are timestamped server-side in UTC; render them in UTC too so the
  // dashboard matches the logs and the broker.
  return new Date(iso)
    .toLocaleString(undefined, {
      timeZone: "UTC",
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    })
    .concat(" UTC");
}

function dealId(trade: Trade): string {
  return trade.broker_deal_reference ?? trade.broker_order_id ?? "—";
}

export function TradesTable({ items }: TradesTableProps) {
  if (items.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No trades yet. Run{" "}
        <code className="font-mono">hedge1-cli hourly-chain</code> with valid
        Capital.com credentials.
      </p>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-44">Created</TableHead>
          <TableHead className="w-20">Asset</TableHead>
          <TableHead className="w-24">Direction</TableHead>
          <TableHead className="w-24">Size</TableHead>
          <TableHead className="w-28">Entry est.</TableHead>
          <TableHead className="w-32">TP / SL</TableHead>
          <TableHead className="w-28">Status</TableHead>
          <TableHead className="w-28">Deal ID</TableHead>
          <TableHead>Failure reason</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((trade) => (
          <TableRow key={trade.id}>
            <TableCell className="font-mono text-xs text-muted-foreground whitespace-nowrap">
              {formatUtc(trade.created_at)}
            </TableCell>
            <TableCell className="text-xs font-medium">{trade.asset}</TableCell>
            <TableCell>
              <DirectionBadge direction={trade.direction} />
            </TableCell>
            <TableCell className="font-mono text-xs">{trade.size}</TableCell>
            <TableCell className="font-mono text-xs">
              {trade.entry_price_estimate}
            </TableCell>
            <TableCell className="font-mono text-xs">
              <span className="text-green-500">{trade.take_profit_price}</span>
              {" / "}
              <span className="text-red-500">{trade.stop_loss_price}</span>
            </TableCell>
            <TableCell>
              <StatusBadge status={trade.status} />
            </TableCell>
            <TableCell
              className="font-mono text-xs text-muted-foreground"
              title={dealId(trade)}
            >
              {dealId(trade).slice(0, 8)}
            </TableCell>
            <TableCell className="text-xs">
              {trade.status === "FAILED" && trade.failure_reason ? (
                <span className="italic text-red-400">
                  {trade.failure_reason}
                </span>
              ) : null}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
