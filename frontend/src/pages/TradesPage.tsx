import { useMemo } from "react";

import { useQuotesQuery } from "@/api/quotes";
import { useTradesQuery } from "@/api/trades";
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

export function TradesPage() {
  const trades = useTradesQuery(50);
  const epicsToWatch = useMemo(() => {
    const list = (trades.data ?? [])
      .filter((t) => t.closed_at === null)
      .map((t) => epicForAsset(t.asset))
      .filter(Boolean);
    return [...new Set(list)];
  }, [trades.data]);
  const quotes = useQuotesQuery(epicsToWatch);

  const isSyncing = trades.isFetching || quotes.isFetching;

  const syncNow = () => {
    trades.refetch();
    quotes.refetch();
  };

  const statusBadge = () => {
    if (trades.isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (trades.isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{trades.data?.length ?? 0} trades</Badge>;
  };

  const lastUpdated = trades.dataUpdatedAt
    ? new Date(trades.dataUpdatedAt).toLocaleTimeString()
    : null;

  const quoteErrors = Object.entries(quotes.data?.errors ?? {});

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-6xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — trades</CardTitle>
            <div className="flex items-center gap-2">
              {statusBadge()}
              <Button
                size="sm"
                variant="outline"
                onClick={syncNow}
                disabled={isSyncing}
              >
                {isSyncing ? "Syncing…" : "Sync now"}
              </Button>
            </div>
          </div>
          <CardDescription>
            Capital.com demo executions · trades + live quotes auto-refresh
            every 30 s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
          </CardDescription>
          {quoteErrors.length > 0 ? (
            <p className="text-xs text-destructive font-mono pt-1">
              Quote errors:{" "}
              {quoteErrors.map(([e, msg]) => `${e}: ${msg}`).join(" · ")}
            </p>
          ) : null}
        </CardHeader>
        <CardContent>
          <TradesTable
            items={trades.data ?? []}
            quotes={quotes.data?.quotes}
          />
        </CardContent>
      </Card>
    </main>
  );
}
