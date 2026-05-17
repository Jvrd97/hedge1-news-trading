import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { PipelineLogsPanel } from "@/components/PipelineLogsPanel";
import { PipelineProgress } from "@/components/PipelineProgress";
import { SignalsTable } from "@/components/SignalsTable";
import {
  usePipelineProgressQuery,
  useRunPipelineMutation,
  useSignalsQuery,
} from "@/api/signals";

export function SignalsPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, isError, dataUpdatedAt } = useSignalsQuery(50);
  const pipelineMutation = useRunPipelineMutation();
  const { data: progress } = usePipelineProgressQuery();
  const [logsOpen, setLogsOpen] = useState<boolean>(() => {
    const stored = localStorage.getItem("signals:logsOpen");
    return stored === "1";
  });

  useEffect(() => {
    localStorage.setItem("signals:logsOpen", logsOpen ? "1" : "0");
  }, [logsOpen]);

  const running = progress?.running ?? false;
  const wasRunning = useRef(false);

  // When a run transitions running → not running, refresh signals + news.
  useEffect(() => {
    if (wasRunning.current && !running) {
      void queryClient.invalidateQueries({ queryKey: ["signals"] });
      void queryClient.invalidateQueries({ queryKey: ["news"] });
    }
    wasRunning.current = running;
  }, [running, queryClient]);

  const statusBadge = () => {
    if (running) return <Badge variant="secondary">running…</Badge>;
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} signals</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  const triggerError =
    pipelineMutation.error?.message ??
    (pipelineMutation.isError ? "failed to start pipeline" : null);

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <div
        className={`grid grid-cols-1 gap-4 w-full max-w-[1600px] mx-auto ${
          logsOpen ? "xl:grid-cols-[minmax(0,1fr)_440px]" : ""
        }`}
      >
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>hedge1 — signals</CardTitle>
              <div className="flex items-center gap-2">
                {statusBadge()}
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setLogsOpen((v) => !v)}
                  title={logsOpen ? "Hide pipeline logs" : "Show pipeline logs"}
                  aria-expanded={logsOpen}
                >
                  {logsOpen ? "Hide logs" : "Show logs"}
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => pipelineMutation.mutate()}
                  disabled={running || pipelineMutation.isPending}
                  title="Trigger one full pipeline cycle: GDELT → Qwen → GPT"
                >
                  {running ? "Running…" : "Run pipeline"}
                </Button>
              </div>
            </div>
            <CardDescription>
              LLM analysis pipeline · auto-refreshes every 30 s
              {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {progress ? <PipelineProgress progress={progress} /> : null}
            <SignalsTable items={data ?? []} />
            {triggerError ? (
              <p className="text-sm text-destructive font-mono">{triggerError}</p>
            ) : null}
          </CardContent>
        </Card>
        {logsOpen ? (
          <>
            {/* backdrop only on small screens — tap to close */}
            <div
              className="fixed inset-0 z-40 bg-black/40 xl:hidden"
              onClick={() => setLogsOpen(false)}
              aria-hidden
            />
            <div
              className={
                "fixed top-0 right-0 z-50 h-dvh w-[88vw] max-w-[440px] " +
                "border-l bg-background shadow-2xl p-3 overflow-auto " +
                "xl:static xl:z-auto xl:w-auto xl:max-w-none xl:border-0 " +
                "xl:shadow-none xl:p-0 xl:overflow-visible " +
                "xl:sticky xl:top-16 xl:self-start xl:h-[calc(100dvh-6rem)]"
              }
            >
              <PipelineLogsPanel />
            </div>
          </>
        ) : null}
      </div>
    </main>
  );
}
