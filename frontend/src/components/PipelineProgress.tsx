import type {
  PipelineFeedItem,
  PipelineProgress as Progress,
  PipelineSynthSignal,
} from "@/api/signals";

const PHASE_LABEL: Record<Progress["phase"], string> = {
  idle: "Idle",
  fetching_news: "Fetching news…",
  analyzing: "Analyzing news (Qwen filter → GPT-4o)…",
  synthesizing: "Synthesizing signals (GPT-5.5)…",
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
      <div className="flex shrink-0 items-center gap-2 font-mono">
        {item.asset ? (
          <span className="rounded border border-border bg-muted/40 px-1.5 py-0.5 text-[10px] uppercase text-muted-foreground">
            {item.asset}
          </span>
        ) : null}
        <span className={resultClass(item.result)}>
          {inFlight ? "analyzing…" : item.result}
        </span>
      </div>
    </div>
  );
}

interface PipelineProgressProps {
  progress: Progress;
}

function synthDirClass(direction: PipelineSynthSignal["direction"]): string {
  return direction === "BUY" ? "text-emerald-500" : "text-destructive";
}

export function PipelineProgress({ progress }: PipelineProgressProps) {
  const { phase, done, total, running, error, signals_created } = progress;
  // `current` / `feed` / `synth_signals` are absent until the backend carrying
  // the live-feed DTO is deployed — tolerate the older shape rather than
  // crashing the page.
  const current = progress.current ?? null;
  const feed = progress.feed ?? [];
  const synthSignals = progress.synth_signals ?? [];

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
      {synthSignals.length > 0 ? (
        <div className="flex flex-wrap gap-2 border-t border-border pt-2 text-xs">
          <span className="text-muted-foreground">Synth:</span>
          {synthSignals.map((s, idx) => (
            <span
              key={`${s.asset}-${idx}`}
              className="flex items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 font-mono"
            >
              <span className="uppercase text-muted-foreground">{s.asset}</span>
              <span className={synthDirClass(s.direction)}>
                {s.direction} {s.confidence.toFixed(2)}
              </span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}
