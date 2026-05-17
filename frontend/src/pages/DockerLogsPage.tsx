import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useDockerLogsQuery, useDockerServicesQuery } from "@/api/docker";

function statusVariant(status: string): "success" | "destructive" | "secondary" {
  if (status === "running") return "success";
  if (status === "exited" || status === "dead") return "destructive";
  return "secondary";
}

export function DockerLogsPage() {
  const { data: services, isLoading: servicesLoading, isError: servicesError } =
    useDockerServicesQuery();
  const [selected, setSelected] = useState<string | null>(null);
  const [autoscroll, setAutoscroll] = useState(true);

  // Default to the first running container once the list loads.
  useEffect(() => {
    if (selected === null && services && services.length > 0) {
      const running = services.find((s) => s.status === "running") ?? services[0];
      if (running) setSelected(running.name);
    }
  }, [services, selected]);

  const { data: logs, isLoading: logsLoading, isError: logsError, error } =
    useDockerLogsQuery(selected);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (autoscroll) bottomRef.current?.scrollIntoView({ block: "end" });
  }, [logs, autoscroll]);

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-6xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — docker logs</CardTitle>
            <Button
              size="sm"
              variant={autoscroll ? "default" : "outline"}
              onClick={() => setAutoscroll(!autoscroll)}
            >
              {autoscroll ? "Autoscroll on" : "Autoscroll off"}
            </Button>
          </div>
          <CardDescription>
            Sibling container logs via docker socket · auto-refreshes every 3s
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            {servicesLoading ? (
              <Badge variant="secondary">loading services…</Badge>
            ) : servicesError ? (
              <Badge variant="destructive">docker socket unavailable</Badge>
            ) : (
              (services ?? []).map((s) => (
                <Button
                  key={s.name}
                  size="sm"
                  variant={selected === s.name ? "default" : "outline"}
                  onClick={() => setSelected(s.name)}
                  className="gap-2"
                >
                  {s.service}
                  <Badge variant={statusVariant(s.status)}>{s.status}</Badge>
                </Button>
              ))
            )}
          </div>

          <div className="max-h-[70vh] overflow-auto rounded border border-border bg-card/30 p-3">
            {selected === null ? (
              <p className="text-sm text-muted-foreground">Select a container above.</p>
            ) : logsLoading ? (
              <p className="text-sm text-muted-foreground">loading logs…</p>
            ) : logsError ? (
              <p className="text-sm text-destructive font-mono">
                {error instanceof Error ? error.message : "failed to load logs"}
              </p>
            ) : (
              <pre className="font-mono text-xs whitespace-pre-wrap break-all leading-relaxed">
                {logs?.logs || "(no log output)"}
              </pre>
            )}
            <div ref={bottomRef} />
          </div>
        </CardContent>
      </Card>
    </main>
  );
}
