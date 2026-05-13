import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NewsTable } from "@/components/NewsTable";
import { useNewsQuery } from "@/api/news";

export function NewsPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useNewsQuery(50);

  const statusBadge = () => {
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} articles</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  return (
    <main className="min-h-dvh bg-background text-foreground p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — news</CardTitle>
            {statusBadge()}
          </div>
          <CardDescription>
            GDELT feed · auto-refreshes every 30s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <NewsTable items={data ?? []} />
        </CardContent>
      </Card>
    </main>
  );
}
