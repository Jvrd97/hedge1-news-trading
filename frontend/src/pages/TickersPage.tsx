import {
  CandlestickSeries,
  createChart,
  LineStyle,
  type CandlestickData,
  type IChartApi,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef, useState } from "react";

import { useEpicsQuery } from "@/api/epics";
import {
  useBackfillPricesMutation,
  usePriceHistoryQuery,
  type Candle,
} from "@/api/prices";
import { useTradesQuery, type Trade } from "@/api/trades";
import { TradesTable } from "@/components/TradesTable";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

import { epicForAsset } from "@/lib/assetMapping";

const ACTIVE_STATUSES: Trade["status"][] = ["PENDING", "SENT", "CONFIRMED"];

function toCandlestickData(candles: Candle[]): CandlestickData[] {
  // Backend now serialises `ts` as a full ISO timestamp for every resolution
  // (DAY/HOUR/MINUTE). Parse it as-is — appending "T00:00:00Z" used to work
  // when the column was date-only but produces NaN for ISO timestamps.
  // Sort + dedupe by `time` so lightweight-charts' asc-ordered assertion
  // never trips on out-of-order or duplicate bars.
  const seen = new Set<number>();
  return candles
    .map((c) => {
      const ms = Date.parse(c.ts);
      return {
        time: (ms / 1000) as UTCTimestamp,
        open: Number(c.open),
        high: Number(c.high),
        low: Number(c.low),
        close: Number(c.close),
      };
    })
    .filter((d) => Number.isFinite(d.time as number))
    .sort((a, b) => (a.time as number) - (b.time as number))
    .filter((d) => {
      if (seen.has(d.time as number)) return false;
      seen.add(d.time as number);
      return true;
    });
}

function CandlestickChart({
  candles,
  overlays,
}: {
  candles: Candle[];
  overlays: Trade[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const chart: IChartApi = createChart(container, {
      autoSize: true,
      layout: {
        background: { color: "transparent" },
        textColor: "#a1a1aa",
      },
      grid: {
        vertLines: { color: "#27272a" },
        horzLines: { color: "#27272a" },
      },
      timeScale: { timeVisible: false, borderColor: "#27272a" },
      rightPriceScale: { borderColor: "#27272a" },
    });
    const series = chart.addSeries(CandlestickSeries);
    series.setData(toCandlestickData(candles));

    for (const trade of overlays) {
      const tag = `#${trade.id} ${trade.direction}`;
      const entryColor = trade.direction === "BUY" ? "#3b82f6" : "#a855f7";
      series.createPriceLine({
        price: Number(trade.entry_price_estimate),
        color: entryColor,
        lineWidth: 1,
        lineStyle: LineStyle.Solid,
        axisLabelVisible: true,
        title: `${tag} entry`,
      });
      series.createPriceLine({
        price: Number(trade.take_profit_price),
        color: "#22c55e",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: `${tag} TP`,
      });
      series.createPriceLine({
        price: Number(trade.stop_loss_price),
        color: "#ef4444",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: `${tag} SL`,
      });
    }

    chart.timeScale().fitContent();

    return () => chart.remove();
  }, [candles, overlays]);

  return <div ref={containerRef} className="h-[480px] w-full" />;
}

export function TickersPage() {
  const { data: epicRows, isLoading: epicsLoading } = useEpicsQuery();
  // Whitelist driven by capital_com_epics (Epics page) — no more hardcoded
  // tracker tuple. Sorted alphabetically for stable button order.
  const tradeableEpics = useMemo(
    () =>
      (epicRows ?? [])
        .filter((e) => e.tradeable)
        .map((e) => e.epic)
        .sort(),
    [epicRows],
  );
  const [epic, setEpic] = useState<string | null>(null);
  // Keep selection valid as the whitelist changes (newly toggled-on epic,
  // currently-selected one untoggled, etc.).
  useEffect(() => {
    if (tradeableEpics.length === 0) {
      setEpic(null);
      return;
    }
    if (epic === null || !tradeableEpics.includes(epic)) {
      setEpic(tradeableEpics[0] ?? null);
    }
  }, [tradeableEpics, epic]);
  const { data, isLoading, isError } = usePriceHistoryQuery(epic);
  const backfill = useBackfillPricesMutation();
  const { data: trades } = useTradesQuery(200);
  const activeTrades = useMemo(
    () =>
      (trades ?? []).filter(
        (t) => t.closed_at === null && ACTIVE_STATUSES.includes(t.status),
      ),
    [trades],
  );
  const overlayTrades = useMemo(
    () => activeTrades.filter((t) => epicForAsset(t.asset) === epic),
    [activeTrades, epic],
  );

  const statusBadge = () => {
    if (backfill.isPending) return <Badge variant="secondary">backfilling…</Badge>;
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    if (!data || data.length === 0)
      return <Badge variant="outline">no data</Badge>;
    return <Badge variant="success">{data.length} candles</Badge>;
  };

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — tickers</CardTitle>
            <div className="flex items-center gap-2">
              {statusBadge()}
              <Button
                size="sm"
                variant="outline"
                onClick={() => backfill.mutate()}
                disabled={backfill.isPending}
              >
                {backfill.isPending ? "Backfilling…" : "Backfill now"}
              </Button>
            </div>
          </div>
          <CardDescription>
            Daily OHLC history from Capital.com · click{" "}
            <span className="font-medium">Backfill now</span> to pull ~2 years
            for every tracked epic.
          </CardDescription>
          <div className="flex items-center gap-2 pt-2 flex-wrap">
            {epicsLoading ? (
              <span className="text-xs text-muted-foreground">Loading tradeable epics…</span>
            ) : tradeableEpics.length === 0 ? (
              <span className="text-xs text-muted-foreground">
                No tradeable epics. Open the Epics tab and toggle some ON.
              </span>
            ) : (
              tradeableEpics.map((e) => (
                <Button
                  key={e}
                  size="sm"
                  variant={e === epic ? "default" : "outline"}
                  onClick={() => setEpic(e)}
                >
                  {e}
                </Button>
              ))
            )}
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {data && data.length > 0 ? (
            <CandlestickChart candles={data} overlays={overlayTrades} />
          ) : (
            <p className="text-sm text-muted-foreground">
              {isLoading
                ? "Loading candle history…"
                : isError
                  ? "Failed to load price history."
                  : `No candles stored for ${epic} yet — click Backfill now.`}
            </p>
          )}
          {backfill.error ? (
            <p className="text-sm text-destructive font-mono">
              {backfill.error.message}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card className="w-full max-w-5xl mx-auto mt-4">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">Active positions</CardTitle>
            <Badge variant={activeTrades.length > 0 ? "success" : "outline"}>
              {activeTrades.length} open
            </Badge>
          </div>
          <CardDescription>
            Trades with no close timestamp · PENDING / SENT / CONFIRMED
          </CardDescription>
        </CardHeader>
        <CardContent>
          {activeTrades.length === 0 ? (
            <p className="text-sm text-muted-foreground text-center py-6">
              No active positions.
            </p>
          ) : (
            <TradesTable items={activeTrades} />
          )}
        </CardContent>
      </Card>
    </main>
  );
}
