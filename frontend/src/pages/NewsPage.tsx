import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NewsTable } from "@/components/NewsTable";
import { useFetchNewsMutation, useNewsQuery } from "@/api/news";

export function NewsPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useNewsQuery(500);
  const fetchMutation = useFetchNewsMutation();

  const statusBadge = () => {
    if (fetchMutation.isPending) return <Badge variant="secondary">fetching…</Badge>;
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} articles</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  const fetchError = fetchMutation.error?.message;
  const lastFetch = fetchMutation.data;

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle>hedge1 — news</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              {statusBadge()}
              <Button
                size="sm"
                variant="outline"
                onClick={() => fetchMutation.mutate()}
                disabled={fetchMutation.isPending}
              >
                {fetchMutation.isPending ? "Fetching…" : "Fetch now"}
              </Button>
            </div>
          </div>
          <CardDescription>
            Currents API feed · auto-refreshes every 30s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
            {lastFetch ? ` · last fetch: ${lastFetch.fetched} new` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <NewsTable items={data ?? []} />
          {fetchError ? (
            <p className="text-sm text-destructive font-mono">{fetchError}</p>
          ) : null}
        </CardContent>
      </Card>
    </main>
  );
}
