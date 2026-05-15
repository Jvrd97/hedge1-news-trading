import type {
  PipelineFeedItem,
  PipelineProgress as Progress,
} from "@/api/signals";

const PHASE_LABEL: Record<Progress["phase"], string> = {
  idle: "Idle",
  fetching_news: "Fetching news…",
  analyzing: "Analyzing news (Qwen filter → GPT-4o)…",
  done: "Completed",
  failed: "Failed",
};

function resultClass(result: string | null): string {
  if (result === null) return "text-muted-foreground";
  if (result.startsWith("BUY")) return "text-emerald-500";
  if (result.startsWith("SELL")) return "text-destructive";
  return "text-muted-foreground";
}

function FeedRow({
  item,
  inFlight,
}: {
  item: PipelineFeedItem;
  inFlight: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-3 py-1.5 text-xs">
      <div className="min-w-0">
        <p className="truncate font-medium">{item.title}</p>
        <p className="truncate text-muted-foreground">{item.snippet}</p>
      </div>
      <span className={`shrink-0 font-mono ${resultClass(item.result)}`}>
        {inFlight ? "analyzing…" : item.result}
      </span>
    </div>
  );
}

interface PipelineProgressProps {
  progress: Progress;
}

export function PipelineProgress({ progress }: PipelineProgressProps) {
  const { phase, done, total, running, error, signals_created } = progress;
  // `current` / `feed` are absent until the backend carrying the live-feed DTO
  // is deployed — tolerate the older shape rather than crashing the page.
  const current = progress.current ?? null;
  const feed = progress.feed ?? [];

  // Don't render anything for a never-run pipeline.
  if (phase === "idle") return null;

  const pct = total > 0 ? Math.round((done / total) * 100) : running ? 0 : 100;
  const barColor =
    phase === "failed"
      ? "bg-destructive"
      : phase === "done"
        ? "bg-emerald-500"
        : "bg-primary";

  return (
    <div className="rounded-md border border-border bg-card/50 p-4 space-y-2">
      <div className="flex items-center justify-between text-sm">
        <span className="font-medium">{PHASE_LABEL[phase]}</span>
        <span className="font-mono text-muted-foreground">
          {phase === "analyzing" ? `${done}/${total}` : ""}
          {signals_created > 0 ? `  ·  ${signals_created} signals` : ""}
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={`h-full transition-all duration-300 ${barColor}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      {error ? (
        <p className="text-xs text-destructive font-mono break-all">{error}</p>
      ) : null}
      {current || feed.length > 0 ? (
        <div className="divide-y divide-border border-t border-border pt-1">
          {current ? <FeedRow item={current} inFlight /> : null}
          {feed.map((item) => (
            <FeedRow key={item.news_id} item={item} inFlight={false} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
