import { useEffect } from "react";

import type { Trade } from "@/api/trades";
import { Button } from "@/components/ui/button";

/**
 * Everything about one trade in a pop-over: where entry, target and stop sit
 * relative to the live price, plus the full broker response.
 *
 * The table can only show a truncated failure reason — the AMZN row wrapped a
 * Capital.com error across ten lines and still cut it off — and the chart page
 * shows the instrument, not this position's levels.
 */
export function TradeDetailDialog({
  trade,
  refPrice,
  onClose,
}: {
  trade: Trade;
  refPrice: number | null;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const entry = Number(trade.entry_price_estimate);
  const tp = Number(trade.take_profit_price);
  const sl = Number(trade.stop_loss_price);
  const isBuy = trade.direction === "BUY";

  // One axis spanning every level plus the live price, padded so the outermost
  // marker is not flush against the edge.
  const points = [entry, tp, sl, ...(refPrice !== null ? [refPrice] : [])];
  const lo = Math.min(...points);
  const hi = Math.max(...points);
  const pad = (hi - lo) * 0.12 || Math.abs(hi) * 0.01 || 1;
  const scale = (v: number) => ((v - (lo - pad)) / (hi - lo + pad * 2)) * 100;

  const marks: { value: number; label: string; color: string }[] = [
    { value: entry, label: "Entry", color: "bg-foreground" },
    { value: tp, label: "TP", color: "bg-emerald-500" },
    { value: sl, label: "SL", color: "bg-destructive" },
  ];
  if (refPrice !== null) {
    marks.push({ value: refPrice, label: "Now", color: "bg-sky-400" });
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
      onClick={onClose}
    >
      <div
        className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-lg border border-border bg-card p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold">
              {trade.asset} · {trade.direction} · {trade.size}
            </h2>
            <p className="mt-0.5 font-mono text-xs text-muted-foreground">
              trade #{trade.id} · intent #{trade.intent_id} · {trade.status}
            </p>
          </div>
          <Button type="button" variant="ghost" size="sm" onClick={onClose}>
            Close
          </Button>
        </div>

        {/* Price ladder: the position at a glance, without leaving the page. */}
        <div className="mt-5">
          <div className="relative h-16">
            <div className="absolute inset-x-0 top-8 h-px bg-border" />
            {marks.map((m) => (
              <div
                key={m.label}
                className="absolute top-0 flex -translate-x-1/2 flex-col items-center"
                style={{ left: `${scale(m.value)}%` }}
              >
                <span className="font-mono text-[10px] text-muted-foreground">
                  {m.label}
                </span>
                <span className={`mt-1 h-6 w-0.5 ${m.color}`} />
                <span className="mt-1 font-mono text-[10px]">
                  {m.value.toFixed(4)}
                </span>
              </div>
            ))}
          </div>
          <p className="mt-1 text-[10px] text-muted-foreground">
            {isBuy
              ? "Long: target above entry, stop below."
              : "Short: target below entry, stop above."}
          </p>
        </div>

        <dl className="mt-5 grid gap-x-6 gap-y-2 sm:grid-cols-2">
          <Row label="Created" value={trade.created_at} />
          <Row label="Closed" value={trade.closed_at ?? "—"} />
          <Row label="Entry estimate" value={trade.entry_price_estimate} />
          <Row label="Close price" value={trade.closed_price ?? "—"} />
          <Row label="Take profit" value={trade.take_profit_price} />
          <Row label="Stop loss" value={trade.stop_loss_price} />
          <Row label="Deal reference" value={trade.broker_deal_reference ?? "—"} />
          <Row label="Order id" value={trade.broker_order_id ?? "—"} />
        </dl>

        {trade.failure_reason ? (
          <div className="mt-5">
            <p className="text-xs font-medium text-destructive">
              Why it failed
            </p>
            {/* Verbatim and wrapped: this is the broker's own message, and
                truncating it is what made the failure unreadable in the table. */}
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded bg-destructive/10 p-3 font-mono text-[11px] text-destructive">
              {trade.failure_reason}
            </pre>
          </div>
        ) : null}

        <div className="mt-5">
          <a
            href={`#/chart/${encodeURIComponent(trade.asset)}`}
            className="text-xs text-primary underline underline-offset-2"
          >
            Open the full chart for {trade.asset} →
          </a>
        </div>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3 border-b border-border/50 py-1">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-mono text-xs">{value}</dd>
    </div>
  );
}
