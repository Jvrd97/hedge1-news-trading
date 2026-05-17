import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

import { useHealthQuery } from "@/api/health";

export function HealthPage() {
  const { data, isLoading, isError, error } = useHealthQuery();

  const renderStatusBadge = () => {
    if (isLoading) {
      return <Badge variant="secondary">checking…</Badge>;
    }
    if (isError) {
      return <Badge variant="destructive">unreachable</Badge>;
    }
    if (data?.status === "ok") {
      return <Badge variant="success">healthy</Badge>;
    }
    return <Badge variant="outline">{data?.status ?? "unknown"}</Badge>;
  };

  return (
    <main className="min-h-dvh bg-background text-foreground flex items-center justify-center p-4 sm:p-8">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — health</CardTitle>
            {renderStatusBadge()}
          </div>
          <CardDescription>
            Slice #1 foundation — end-to-end smoke from FastAPI through to React.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-[120px_1fr] gap-y-2 text-sm">
            <dt className="text-muted-foreground">api status</dt>
            <dd className="font-mono">{data?.status ?? "—"}</dd>
            <dt className="text-muted-foreground">db</dt>
            <dd className="font-mono">{data?.db ?? "—"}</dd>
            {isError && error instanceof Error ? (
              <>
                <dt className="text-muted-foreground">error</dt>
                <dd className="font-mono text-destructive">{error.message}</dd>
              </>
            ) : null}
          </dl>
        </CardContent>
      </Card>
    </main>
  );
}
