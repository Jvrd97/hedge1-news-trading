import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  LineStyle,
  type CandlestickData,
  type IChartApi,
  type SeriesMarker,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";

import type {
  ChartCandle,
  ChartMarker,
  ChartRejectedMarker,
} from "@/api/chart";

interface PriceChartProps {
  candles: ChartCandle[];
  markers: ChartMarker[];
  rejected: ChartRejectedMarker[];
  onMarkerClick: (marker: ChartMarker, kind: "entry" | "exit") => void;
  onRejectedClick: (marker: ChartRejectedMarker) => void;
}

type ResolvedKind = "entry" | "exit" | "rejected";

interface ResolvedMarker {
  /** Discriminator over `source` payload; lightweight-charts only emits a
   * bar timestamp on click, so we look up the source by nearest-time match. */
  kind: ResolvedKind;
  time: UTCTimestamp;
  executed?: ChartMarker;
  rejected?: ChartRejectedMarker;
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

function buildMarkers(
  items: ChartMarker[],
  rejected: ChartRejectedMarker[],
): ResolvedMarker[] {
  const out: ResolvedMarker[] = [];
  for (const m of items) {
    const entryMs = Date.parse(m.entry_ts);
    if (Number.isFinite(entryMs)) {
      out.push({ executed: m, kind: "entry", time: (entryMs / 1000) as UTCTimestamp });
    }
    if (m.exit_ts !== null) {
      const exitMs = Date.parse(m.exit_ts);
      if (Number.isFinite(exitMs)) {
        out.push({ executed: m, kind: "exit", time: (exitMs / 1000) as UTCTimestamp });
      }
    }
  }
  for (const r of rejected) {
    const ts = Date.parse(r.decision_ts);
    if (Number.isFinite(ts)) {
      out.push({ rejected: r, kind: "rejected", time: (ts / 1000) as UTCTimestamp });
    }
  }
  return out.sort((a, b) => (a.time as number) - (b.time as number));
}

export function PriceChart({
  candles,
  markers,
  rejected,
  onMarkerClick,
  onRejectedClick,
}: PriceChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const onMarkerClickRef = useRef(onMarkerClick);
  const onRejectedClickRef = useRef(onRejectedClick);
  onMarkerClickRef.current = onMarkerClick;
  onRejectedClickRef.current = onRejectedClick;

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

    const resolved = buildMarkers(markers, rejected);
    const seriesMarkers: SeriesMarker<UTCTimestamp>[] = resolved.map((m) => {
      if (m.kind === "rejected") {
        // ◇ glyph isn't natively supported — circle in amber distinguishes
        // visually from BUY-green / SELL-red entry arrows + grey exit dots.
        return {
          time: m.time,
          position: "aboveBar",
          color: "#f59e0b",
          shape: "circle",
          text: `NONE #${m.rejected!.synthesis_id}`,
        };
      }
      const executed = m.executed!;
      const isEntry = m.kind === "entry";
      const isBuy = executed.direction === "BUY";
      const estimate = executed.signal_entry_price_estimate;
      const slippage =
        isEntry && estimate !== null
          ? Number(executed.entry_price) - Number(estimate)
          : null;
      const slippageLabel =
        slippage === null
          ? ""
          : ` Δ${slippage >= 0 ? "+" : ""}${slippage.toFixed(2)}`;
      return {
        time: m.time,
        position: isEntry ? (isBuy ? "belowBar" : "aboveBar") : "inBar",
        color: isEntry ? (isBuy ? "#22c55e" : "#ef4444") : "#a1a1aa",
        shape: isEntry ? (isBuy ? "arrowUp" : "arrowDown") : "circle",
        text: isEntry ? `#${executed.trade_id}${slippageLabel}` : "exit",
      };
    });
    createSeriesMarkers(series, seriesMarkers);

    // SL/TP horizontal lines per executed trade. `createPriceLine` spans the
    // whole chart width — bounding them to entry → exit/now is not natively
    // supported by lightweight-charts. Cheap label distinguishes overlapping
    // lines from different trades on the same axis.
    for (const m of markers) {
      const tag = `#${m.trade_id}`;
      series.createPriceLine({
        price: Number(m.tp_price),
        color: "#22c55e",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: `${tag} TP`,
      });
      series.createPriceLine({
        price: Number(m.sl_price),
        color: "#ef4444",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: `${tag} SL`,
      });
    }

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
        if (best.kind === "rejected" && best.rejected) {
          onRejectedClickRef.current(best.rejected);
        } else if (best.executed) {
          onMarkerClickRef.current(best.executed, best.kind as "entry" | "exit");
        }
      }
    };
    chart.subscribeClick(clickHandler);

    chart.timeScale().fitContent();

    return () => {
      chart.unsubscribeClick(clickHandler);
      chart.remove();
    };
  }, [candles, markers, rejected]);

  return <div ref={containerRef} className="h-[520px] w-full" />;
}
