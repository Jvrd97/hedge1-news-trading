import { useState } from "react";

import type { SignalItem } from "@/api/signals";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { ConfidenceBar } from "./ConfidenceBar";
import { DirectionBadge } from "./DirectionBadge";

interface SignalsTableProps {
  items: SignalItem[];
}

function buildChartHref(
  asset: string,
  runId: number | null,
  synthesisId: number | null,
): string {
  const params = new URLSearchParams();
  if (runId !== null) params.set("around", String(runId));
  if (synthesisId !== null) params.set("synthesis", String(synthesisId));
  const query = params.toString();
  const base = `#/chart/${encodeURIComponent(asset)}`;
  return query.length > 0 ? `${base}?${query}` : base;
}

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

// Absolute prices are shown when present (ADR-0023); the legacy pct is exposed
// in the cell tooltip. "—" marks signals created before migration 0009.
function PriceCell({ price, pct, pctLabel }: {
  price: string | null;
  pct: number;
  pctLabel: string;
}) {
  if (price === null) {
    return <span className="text-xs text-muted-foreground">—</span>;
  }
  return (
    <span
      className="text-xs font-mono"
      title={`${pctLabel}: ${pct}%`}
    >
      {price}
    </span>
  );
}

export function SignalsTable({ items }: SignalsTableProps) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());

  const toggle = (id: number) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  if (items.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No signals yet. Run{" "}
        <code className="font-mono">hedge1-cli hourly-chain</code> after news
        ingestion.
      </p>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-36">Created</TableHead>
          <TableHead className="w-20">Asset</TableHead>
          <TableHead className="w-20">Direction</TableHead>
          <TableHead className="w-32">Confidence</TableHead>
          <TableHead className="w-24">Entry est.</TableHead>
          <TableHead className="w-24">TP price</TableHead>
          <TableHead className="w-24">SL price</TableHead>
          <TableHead className="w-24">Status</TableHead>
          <TableHead>News / Reasoning</TableHead>
          <TableHead className="w-12">Chart</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow
            key={item.id}
            className="cursor-pointer"
            onClick={() => toggle(item.id)}
          >
            <TableCell className="font-mono text-xs text-muted-foreground whitespace-nowrap">
              {formatDate(item.created_at)}
            </TableCell>
            <TableCell className="text-xs font-medium">{item.asset}</TableCell>
            <TableCell>
              <DirectionBadge direction={item.direction} />
              {item.clamped && (
                <span className="ml-1 text-xs text-yellow-500" title="Values were clamped">
                  ⚠
                </span>
              )}
            </TableCell>
            <TableCell>
              <ConfidenceBar value={item.confidence} />
            </TableCell>
            <TableCell>
              <PriceCell
                price={item.entry_price_estimate}
                pct={item.entry_offset_pct}
                pctLabel="entry offset"
              />
            </TableCell>
            <TableCell>
              <PriceCell
                price={item.take_profit_price}
                pct={item.take_profit_pct}
                pctLabel="take profit"
              />
            </TableCell>
            <TableCell>
              <PriceCell
                price={item.stop_loss_price}
                pct={item.stop_loss_pct}
                pctLabel="stop loss"
              />
            </TableCell>
            <TableCell>
              {item.processed_at ? (
                <Badge
                  variant="success"
                  title={`Processed ${formatDate(item.processed_at)}`}
                >
                  processed
                </Badge>
              ) : (
                <Badge variant="secondary">pending</Badge>
              )}
            </TableCell>
            <TableCell>
              <a
                href={item.news_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-xs text-muted-foreground hover:text-foreground hover:underline line-clamp-1"
                onClick={(e) => e.stopPropagation()}
              >
                {item.news_title || item.news_url}
              </a>
              <p
                className={`text-xs mt-1 ${
                  expanded.has(item.id) ? "text-foreground" : "text-muted-foreground line-clamp-1"
                }`}
              >
                {item.reasoning}
              </p>
            </TableCell>
            <TableCell onClick={(e) => e.stopPropagation()}>
              <a
                href={buildChartHref(item.asset, item.run_id, item.synthesis_id)}
                title="Open chart"
                aria-label={`Open chart for ${item.asset}`}
                className="inline-flex items-center justify-center px-2 py-1 rounded text-sm hover:bg-accent"
              >
                📈
              </a>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
