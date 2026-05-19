import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  type CandlestickData,
  type IChartApi,
  type SeriesMarker,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";

import type { ChartCandle, ChartMarker } from "@/api/chart";

interface PriceChartProps {
  candles: ChartCandle[];
  markers: ChartMarker[];
  onMarkerClick: (marker: ChartMarker, kind: "entry" | "exit") => void;
}

interface ResolvedMarker {
  source: ChartMarker;
  kind: "entry" | "exit";
  time: UTCTimestamp;
}

function toCandlestickData(candles: ChartCandle[]): CandlestickData[] {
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

function buildMarkers(items: ChartMarker[]): ResolvedMarker[] {
  const out: ResolvedMarker[] = [];
  for (const m of items) {
    const entryMs = Date.parse(m.entry_ts);
    if (Number.isFinite(entryMs)) {
      out.push({ source: m, kind: "entry", time: (entryMs / 1000) as UTCTimestamp });
    }
    if (m.exit_ts !== null) {
      const exitMs = Date.parse(m.exit_ts);
      if (Number.isFinite(exitMs)) {
        out.push({ source: m, kind: "exit", time: (exitMs / 1000) as UTCTimestamp });
      }
    }
  }
  return out.sort((a, b) => (a.time as number) - (b.time as number));
}

export function PriceChart({ candles, markers, onMarkerClick }: PriceChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const onMarkerClickRef = useRef(onMarkerClick);
  onMarkerClickRef.current = onMarkerClick;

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
      timeScale: { timeVisible: true, borderColor: "#27272a" },
      rightPriceScale: { borderColor: "#27272a" },
    });
    const series = chart.addSeries(CandlestickSeries);
    series.setData(toCandlestickData(candles));

    const resolved = buildMarkers(markers);
    const seriesMarkers: SeriesMarker<UTCTimestamp>[] = resolved.map((m) => {
      const isEntry = m.kind === "entry";
      const isBuy = m.source.direction === "BUY";
      return {
        time: m.time,
        position: isEntry
          ? isBuy
            ? "belowBar"
            : "aboveBar"
          : "inBar",
        color: isEntry ? (isBuy ? "#22c55e" : "#ef4444") : "#a1a1aa",
        shape: isEntry ? (isBuy ? "arrowUp" : "arrowDown") : "circle",
        text: isEntry ? `#${m.source.trade_id}` : "exit",
      };
    });
    createSeriesMarkers(series, seriesMarkers);

    const clickHandler = (param: Parameters<Parameters<typeof chart.subscribeClick>[0]>[0]) => {
      if (param.time === undefined) return;
      const t = param.time as UTCTimestamp;
      // Pick the resolved marker nearest the clicked time. lightweight-charts
      // only emits the bar timestamp, not the marker identity — close-match
      // lookup is sufficient because we never stack >1 marker on a single bar.
      let best: ResolvedMarker | null = null;
      let bestDelta = Number.POSITIVE_INFINITY;
      for (const m of resolved) {
        const delta = Math.abs((m.time as number) - (t as number));
        if (delta < bestDelta) {
          best = m;
          bestDelta = delta;
        }
      }
      // Tolerance: half a 15-minute bar = 450s.
      if (best !== null && bestDelta <= 450) {
        onMarkerClickRef.current(best.source, best.kind);
      }
    };
    chart.subscribeClick(clickHandler);

    chart.timeScale().fitContent();

    return () => {
      chart.unsubscribeClick(clickHandler);
      chart.remove();
    };
  }, [candles, markers]);

  return <div ref={containerRef} className="h-[520px] w-full" />;
}
