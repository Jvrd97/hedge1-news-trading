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
import { useLogsQuery, type LogEntry, type LogLevel } from "@/api/logs";

const LEVELS: LogLevel[] = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];

const LEVEL_VARIANT: Record<LogLevel, "secondary" | "success" | "destructive" | "outline"> = {
  DEBUG: "outline",
  INFO: "secondary",
  WARNING: "outline",
  ERROR: "destructive",
  CRITICAL: "destructive",
};

const LEVEL_TEXT: Record<LogLevel, string> = {
  DEBUG: "text-muted-foreground",
  INFO: "text-foreground",
  WARNING: "text-yellow-300",
  ERROR: "text-destructive",
  CRITICAL: "text-destructive font-bold",
};

function formatTimestamp(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString("en-GB", { hour12: false }) + "." + d.getMilliseconds().toString().padStart(3, "0");
}

function LogRow({ entry }: { entry: LogEntry }) {
  const extrasKeys = Object.keys(entry.extras).filter(k => k !== "color_message");
  return (
    <div className="font-mono text-xs leading-relaxed grid grid-cols-[7em_5em_1fr] gap-2 py-1 border-b border-border/40 last:border-0">
      <span className="text-muted-foreground">{formatTimestamp(entry.timestamp)}</span>
      <Badge variant={LEVEL_VARIANT[entry.level]} className="justify-self-start">{entry.level}</Badge>
      <div className="break-all">
        <span className="text-muted-foreground mr-2">{entry.logger}</span>
        <span className={LEVEL_TEXT[entry.level]}>{entry.message}</span>
        {extrasKeys.length > 0 ? (
          <span className="text-muted-foreground ml-2">
            {extrasKeys
              .map(k => `${k}=${JSON.stringify(entry.extras[k])}`)
              .join(" ")}
          </span>
        ) : null}
      </div>
    </div>
  );
}

export function LogsPage() {
  const [level, setLevel] = useState<LogLevel>("INFO");
  const [autoscroll, setAutoscroll] = useState(true);
  const { data, isLoading, isError, dataUpdatedAt } = useLogsQuery({ level });
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const [copied, setCopied] = useState(false);

  const handleCopyAll = async () => {
    if (!data || data.length === 0) return;
    const text = data
      .map(entry => {
        const extrasKeys = Object.keys(entry.extras).filter(k => k !== "color_message");
        const extras = extrasKeys.length > 0
          ? " " + extrasKeys.map(k => `${k}=${JSON.stringify(entry.extras[k])}`).join(" ")
          : "";
        return `${entry.timestamp} ${entry.level} ${entry.logger} ${entry.message}${extras}`;
      })
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard API unavailable (e.g. non-HTTPS context) — fall back
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    }
  };

  useEffect(() => {
    if (autoscroll) {
      bottomRef.current?.scrollIntoView({ block: "end" });
    }
  }, [data, autoscroll]);

  const statusBadge = () => {
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} entries</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-6xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — logs</CardTitle>
            <div className="flex items-center gap-2">
              {statusBadge()}
              <div className="flex items-center gap-1">
                {LEVELS.map(l => (
                  <Button
                    key={l}
                    size="sm"
                    variant={level === l ? "default" : "outline"}
                    onClick={() => setLevel(l)}
                  >
                    {l}
                  </Button>
                ))}
              </div>
              <Button
                size="sm"
                variant={autoscroll ? "default" : "outline"}
                onClick={() => setAutoscroll(!autoscroll)}
                title="Scroll to newest entry on update"
              >
                {autoscroll ? "Autoscroll on" : "Autoscroll off"}
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={handleCopyAll}
                disabled={!data || data.length === 0}
                title="Copy all visible log entries to clipboard"
              >
                {copied ? "Copied!" : "Copy all"}
              </Button>
            </div>
          </div>
          <CardDescription>
            In-memory ring buffer (last 500) · auto-refreshes every 3s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
            {" · resets on backend restart"}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="max-h-[70vh] overflow-y-auto rounded border border-border bg-card/30 p-2">
            {data && data.length > 0 ? (
              data.map((entry, i) => (
                <LogRow key={`${entry.timestamp}-${i}`} entry={entry} />
              ))
            ) : (
              <p className="text-sm text-muted-foreground p-4">No log entries at this level yet.</p>
            )}
            <div ref={bottomRef} />
          </div>
        </CardContent>
      </Card>
    </main>
  );
}
