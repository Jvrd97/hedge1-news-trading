import type { Quote } from "@/api/quotes";
import type { Trade } from "@/api/trades";
import { useState } from "react";

import { TradeDetailDialog } from "@/components/TradeDetailDialog";
import { epicForAsset } from "@/lib/assetMapping";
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
  quotes?: Record<string, Quote>;
}

interface PnL {
  /** Absolute P&L in price units × size (e.g. €). */
  amount: number;
  /** P&L as a percentage of the entry notional. */
  percent: number;
}

function computePnL(trade: Trade, mid: number): PnL {
  const entry = Number(trade.entry_price_estimate);
  const size = Number(trade.size);
  const delta = trade.direction === "BUY" ? mid - entry : entry - mid;
  const amount = delta * size;
  const percent = entry > 0 ? (delta / entry) * 100 : 0;
  return { amount, percent };
}

function formatSigned(n: number, digits = 2): string {
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(digits)}`;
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

export function TradesTable({ items, quotes }: TradesTableProps) {
  // The row that is currently expanded, with the reference price already
  // resolved so the dialog does not recompute quote lookups.
  const [detail, setDetail] = useState<{
    trade: Trade;
    refPrice: number | null;
  } | null>(null);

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
    <>
    {detail ? (
      <TradeDetailDialog
        trade={detail.trade}
        refPrice={detail.refPrice}
        onClose={() => setDetail(null)}
      />
    ) : null}
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-44">Created</TableHead>
          <TableHead className="w-20">Asset</TableHead>
          <TableHead className="w-24">Direction</TableHead>
          <TableHead className="w-24">Size</TableHead>
          <TableHead className="w-28">Entry est.</TableHead>
          <TableHead className="w-32">TP / SL</TableHead>
          <TableHead className="w-24">Current</TableHead>
          <TableHead className="w-32">P&amp;L</TableHead>
          <TableHead className="w-28">Status</TableHead>
          <TableHead className="w-28">Deal ID</TableHead>
          <TableHead>Failure reason</TableHead>
          <TableHead className="w-12">Chart</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((trade) => {
          const isClosed = trade.closed_at !== null;
          const closedPrice = trade.closed_price
            ? Number(trade.closed_price)
            : null;
          const epic = epicForAsset(trade.asset);
          const liveMid = quotes?.[epic] ? Number(quotes[epic].mid) : null;
          // For closed trades: P&L from the actual close price. For open
          // trades: from the latest mid. Without a price source we render —.
          const refPrice = isClosed ? closedPrice : liveMid;
          const pnl = refPrice !== null ? computePnL(trade, refPrice) : null;
          const pnlClass = pnl
            ? pnl.amount > 0
              ? "text-green-500"
              : pnl.amount < 0
                ? "text-red-500"
                : "text-muted-foreground"
            : "text-muted-foreground";
          return (
          <TableRow
            key={trade.id}
            onClick={() => setDetail({ trade, refPrice })}
            className="cursor-pointer"
            title="Open trade details"
          >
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
            <TableCell className="font-mono text-xs">
              {refPrice !== null ? (
                <span title={isClosed ? "Closed price" : "Live mid"}>
                  {refPrice.toFixed(2)}
                </span>
              ) : (
                <span className="text-muted-foreground">—</span>
              )}
            </TableCell>
            <TableCell className={`font-mono text-xs ${pnlClass}`}>
              {pnl ? (
                <>
                  {formatSigned(pnl.amount)}
                  <span className="text-muted-foreground">
                    {" "}({formatSigned(pnl.percent, 2)}%)
                  </span>
                </>
              ) : (
                <span className="text-muted-foreground">—</span>
              )}
            </TableCell>
            <TableCell>
              <StatusBadge status={trade.status} closed={isClosed} />
            </TableCell>
            <TableCell
              className="font-mono text-xs text-muted-foreground"
              title={dealId(trade)}
            >
              {dealId(trade).slice(0, 8)}
            </TableCell>
            {/* One line with the reason on hover: the full broker message
                wrapped across ten lines and stretched the row (run11 UI). */}
            <TableCell className="max-w-[14rem] text-xs">
              {trade.failure_reason ? (
                <span
                  className="block truncate italic text-red-400"
                  title={trade.failure_reason}
                >
                  {trade.failure_reason}
                </span>
              ) : null}
            </TableCell>
            <TableCell>
              <a
                href={`#/chart/${encodeURIComponent(trade.asset)}`}
                onClick={(e) => e.stopPropagation()}
                title="Open chart"
                aria-label={`Open chart for ${trade.asset}`}
                className="inline-flex items-center justify-center px-2 py-1 rounded text-sm hover:bg-accent"
              >
                📈
              </a>
            </TableCell>
          </TableRow>
          );
        })}
      </TableBody>
    </Table>
    </>
  );
}
