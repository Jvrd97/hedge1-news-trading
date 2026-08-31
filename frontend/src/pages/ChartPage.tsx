import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import {
  useChartCandlesQuery,
  useChartMarkersQuery,
  type ChartMarker,
  type ChartRejectedMarker,
} from "@/api/chart";
import { DecisionSidePanel } from "@/components/DecisionSidePanel";
import { PriceChart } from "@/components/PriceChart";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

interface ChartPageProps {
  asset: string;
  /** Optional `?around=<run_id>` hint — currently informational only; the
   * window is anchored to "now - 24h / now" until run timestamps are wired in. */
  aroundRunId: number | null;
  /** Optional `?synthesis=<id>` hint — when present, auto-opens the side
   * panel for that synthesis on mount so deep-links from SignalsTable / the
   * run drill-down land directly on the originating decision. */
  initialSynthesisId: number | null;
}

const WINDOW_HOURS_BEFORE = 24;

function buildWindow(): { from: string; to: string } {
  const now = Date.now();
  const fromMs = now - WINDOW_HOURS_BEFORE * 3600_000;
  // The window must not reach into the future: Capital.com answers
  // {"errorCode":"error.invalid.daterange"} and the chart showed nothing at
  // all. It used to ask for now + 24h to leave room on the right edge.
  const toMs = now;
  // Capital.com expects naive ISO-8601 in UTC; FastAPI accepts ISO with offset.
  return {
    from: new Date(fromMs).toISOString(),
    to: new Date(toMs).toISOString(),
  };
}

export function ChartPage({
  asset,
  aroundRunId,
  initialSynthesisId,
}: ChartPageProps) {
  const queryClient = useQueryClient();
  const [windowKey, setWindowKey] = useState(0);
  // Collapsing the panel gives the chart the full width; clicking a marker
  // brings it back, since a hidden panel would swallow that click's result.
  const [panelOpen, setPanelOpen] = useState(true);
  const window = useMemo(() => buildWindow(), [windowKey]);
  const [selectedSynthesis, setSelectedSynthesis] = useState<number | null>(
    initialSynthesisId,
  );
  const [selectedSlippage, setSelectedSlippage] = useState<
    { estimate: string; fill: string } | null
  >(null);

  const candlesQuery = useChartCandlesQuery(asset, window.from, window.to);
  const markersQuery = useChartMarkersQuery(asset, window.from, window.to);

  const onRefresh = () => {
    setWindowKey((k) => k + 1);
    queryClient.invalidateQueries({ queryKey: ["chart-candles", asset] });
    queryClient.invalidateQueries({ queryKey: ["chart-markers", asset] });
  };

  const onMarkerClick = (marker: ChartMarker) => {
    // Reopen: picking a marker with the panel hidden would otherwise look
    // like nothing happened.
    setPanelOpen(true);
    setSelectedSynthesis(marker.synthesis_id);
    setSelectedSlippage(
      marker.signal_entry_price_estimate === null
        ? null
        : { estimate: marker.signal_entry_price_estimate, fill: marker.entry_price },
    );
  };

  const onRejectedClick = (marker: ChartRejectedMarker) => {
    setPanelOpen(true);
    setSelectedSynthesis(marker.synthesis_id);
    setSelectedSlippage(null);
  };

  const noEpicMapping =
    candlesQuery.data !== undefined && candlesQuery.data.epic === null;

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-6xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div>
              <CardTitle>Chart — {asset}</CardTitle>
              <CardDescription>
                {aroundRunId === null
                  ? "Last 24 hours of price action with executed-trade markers."
                  : `Centered on run #${aroundRunId}.`}
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              {candlesQuery.isLoading ? (
                <Badge variant="secondary">loading…</Badge>
              ) : candlesQuery.isError ? (
                <Badge variant="destructive">candles error</Badge>
              ) : (
                <Badge variant="success">
                  {candlesQuery.data?.bars.length ?? 0} candles
                </Badge>
              )}
              {markersQuery.isLoading ? (
                <Badge variant="secondary">markers…</Badge>
              ) : markersQuery.isError ? (
                <Badge variant="destructive">markers error</Badge>
              ) : (
                <Badge variant="outline">
                  {markersQuery.data?.markers.length ?? 0} markers
                </Badge>
              )}
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setPanelOpen((open) => !open)}
                title={
                  panelOpen
                    ? "Hide the decision panel and use the full width"
                    : "Show the decision panel"
                }
              >
                {panelOpen ? "Hide panel" : "Show panel"}
              </Button>
              <Button size="sm" variant="outline" onClick={onRefresh}>
                Refresh
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent
          className={`grid grid-cols-1 gap-4 ${
            panelOpen ? "lg:grid-cols-[1fr_22rem]" : ""
          }`}
        >
          <div>
            {noEpicMapping ? (
              <p className="text-sm text-muted-foreground text-center py-12">
                No Capital.com epic mapping for <code>{asset}</code>.
              </p>
            ) : candlesQuery.isError ? (
              <p className="text-sm text-red-400 text-center py-12">
                {candlesQuery.error instanceof Error
                  ? candlesQuery.error.message
                  : "Failed to load candles."}
              </p>
            ) : (
              <PriceChart
                candles={candlesQuery.data?.bars ?? []}
                markers={markersQuery.data?.markers ?? []}
                rejected={markersQuery.data?.rejected ?? []}
                onMarkerClick={onMarkerClick}
                onRejectedClick={onRejectedClick}
              />
            )}
          </div>
          {panelOpen ? (
            <DecisionSidePanel
              synthesisId={selectedSynthesis}
              slippage={selectedSlippage}
            />
          ) : null}
        </CardContent>
      </Card>
    </main>
  );
}
