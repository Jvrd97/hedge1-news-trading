import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { SignalsTable } from "@/components/SignalsTable";
import { useRunPipelineMutation, useSignalsQuery } from "@/api/signals";

export function SignalsPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useSignalsQuery(50);
  const pipelineMutation = useRunPipelineMutation();

  const statusBadge = () => {
    if (pipelineMutation.isPending) return <Badge variant="secondary">running…</Badge>;
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} signals</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  const pipelineError = pipelineMutation.error?.message;

  return (
    <main className="min-h-dvh bg-background text-foreground p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — signals</CardTitle>
            <div className="flex items-center gap-2">
              {statusBadge()}
              <Button
                size="sm"
                variant="outline"
                onClick={() => pipelineMutation.mutate()}
                disabled={pipelineMutation.isPending}
                title="Trigger one full pipeline cycle: GDELT → Qwen → GPT (30-60 s)"
              >
                {pipelineMutation.isPending ? "Running…" : "Run pipeline"}
              </Button>
            </div>
          </div>
          <CardDescription>
            LLM analysis pipeline · auto-refreshes every 30 s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <SignalsTable items={data ?? []} />
          {pipelineError ? (
            <p className="text-sm text-destructive font-mono">{pipelineError}</p>
          ) : null}
        </CardContent>
      </Card>
    </main>
  );
}
