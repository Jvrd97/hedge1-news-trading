import {
  CandlestickSeries,
  createChart,
  type CandlestickData,
  type IChartApi,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef, useState } from "react";

import {
  TRACKED_EPICS,
  useBackfillPricesMutation,
  usePriceHistoryQuery,
  type Candle,
  type TrackedEpic,
} from "@/api/prices";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

function toCandlestickData(candles: Candle[]): CandlestickData[] {
  return candles.map((c) => ({
    // Daily candles — the date string is parsed to a UTC day by the lib.
    time: (Date.parse(`${c.ts}T00:00:00Z`) / 1000) as UTCTimestamp,
    open: Number(c.open),
    high: Number(c.high),
    low: Number(c.low),
    close: Number(c.close),
  }));
}

function CandlestickChart({ candles }: { candles: Candle[] }) {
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
    chart.timeScale().fitContent();

    return () => chart.remove();
  }, [candles]);

  return <div ref={containerRef} className="h-[480px] w-full" />;
}

export function TickersPage() {
  const [epic, setEpic] = useState<TrackedEpic>(TRACKED_EPICS[0]);
  const { data, isLoading, isError } = usePriceHistoryQuery(epic);
  const backfill = useBackfillPricesMutation();

  const statusBadge = () => {
    if (backfill.isPending) return <Badge variant="secondary">backfilling…</Badge>;
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    if (!data || data.length === 0)
      return <Badge variant="outline">no data</Badge>;
    return <Badge variant="success">{data.length} candles</Badge>;
  };

  return (
    <main className="min-h-dvh bg-background text-foreground p-8">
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
          <div className="flex items-center gap-2 pt-2">
            {TRACKED_EPICS.map((e) => (
              <Button
                key={e}
                size="sm"
                variant={e === epic ? "default" : "outline"}
                onClick={() => setEpic(e)}
              >
                {e}
              </Button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {data && data.length > 0 ? (
            <CandlestickChart candles={data} />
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
    </main>
  );
}
