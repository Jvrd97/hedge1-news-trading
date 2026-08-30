import { Fragment, useEffect, useState } from "react";

import type {
  PipelineFeedItem,
  PipelinePhase,
  PipelineProgress as Progress,
  PipelineSynthSignal,
} from "@/api/signals";
import { LiveConsiliumFeed } from "@/components/LiveConsiliumFeed";

const PHASE_LABEL: Record<Progress["phase"], string> = {
  idle: "Idle",
  fetching_news: "Fetching news…",
  analyzing: "Analyzing news (Qwen filter → GPT-4o)…",
  synthesizing: "Synthesizing signals (GPT-5.5)…",
  done: "Completed",
  failed: "Failed",
};

const STEPS: { id: PipelinePhase; label: string }[] = [
  { id: "fetching_news", label: "Fetch" },
  { id: "analyzing", label: "Analyze" },
  { id: "synthesizing", label: "Synth" },
  { id: "done", label: "Done" },
];

const OTHER_COLUMN = { id: "OTHER", label: "Other" };

// Asset columns are derived from the live tradeable-epics set sent by the
// backend (progress.classifier_assets) plus an "Other" bucket for irrelevant
// / unclassified news. Falls back to a static seed if the backend hasn't sent
// the field yet (older version or never-run pipeline).
function buildAssetColumns(
  classifierAssets: string[] | undefined,
): { id: string; label: string }[] {
  const seed = classifierAssets && classifierAssets.length > 0
    ? classifierAssets
    : ["US500", "GOLD", "OIL_CRUDE"];
  return [...seed.map((id) => ({ id, label: id })), OTHER_COLUMN];
}

type StageId = "filter" | "synth";
type StepStatus = "pending" | "active" | "completed" | "failed";

// ── stepper ──────────────────────────────────────────────────────────────────

function stepStatus(step: PipelinePhase, current: PipelinePhase): StepStatus {
  if (current === "failed") {
    if (step === "done") return "pending";
    return "failed";
  }
  const order = STEPS.map((s) => s.id);
  const stepIdx = order.indexOf(step);
  const currentIdx = order.indexOf(current);
  if (currentIdx < 0) return "pending";
  if (stepIdx < currentIdx) return "completed";
  if (stepIdx === currentIdx) return "active";
  return "pending";
}

function formatDuration(seconds: number): string {
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds - m * 60);
  return `${m}m${s.toString().padStart(2, "0")}s`;
}

function useLiveSeconds(startedAt: string | undefined, active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(id);
  }, [active]);
  if (!startedAt) return 0;
  return Math.max(0, (now - new Date(startedAt).getTime()) / 1000);
}

function StepNode({
  status,
  label,
  duration,
}: {
  status: StepStatus;
  label: string;
  duration: string | null;
}) {
  const circleBase =
    "flex h-6 w-6 items-center justify-center rounded-full border text-[10px] font-semibold";
  const circleClass =
    status === "completed"
      ? `${circleBase} border-emerald-500 bg-emerald-500/10 text-emerald-500`
      : status === "active"
        ? `${circleBase} border-primary bg-primary/10 text-primary animate-pulse`
        : status === "failed"
          ? `${circleBase} border-destructive bg-destructive/10 text-destructive`
          : `${circleBase} border-border bg-card text-muted-foreground`;
  const labelClass =
    status === "active"
      ? "text-foreground"
      : status === "completed"
        ? "text-emerald-500"
        : status === "failed"
          ? "text-destructive"
          : "text-muted-foreground";
  return (
    <div className="flex shrink-0 flex-col items-center gap-1">
      <div className={circleClass}>
        {status === "completed" ? "✓" : status === "failed" ? "✕" : ""}
      </div>
      <div className={`text-[11px] font-medium ${labelClass}`}>{label}</div>
      <div className="h-3 font-mono text-[10px] text-muted-foreground">
        {duration ?? ""}
      </div>
    </div>
  );
}

function StepConnector({ filled }: { filled: boolean }) {
  return (
    <div className="mt-3 h-[2px] min-w-[24px] flex-1 rounded-full bg-border">
      {filled ? <div className="h-full rounded-full bg-emerald-500" /> : null}
    </div>
  );
}

function Stepper({ progress }: { progress: Progress }) {
  const phaseDurations = progress.phase_durations ?? {};
  const phaseStarts = progress.phase_started_at ?? {};
  const activePhase = progress.phase;
  const activeStartedAt = phaseStarts[activePhase];
  const livePhaseActive = progress.running && activePhase !== "idle";
  const liveSeconds = useLiveSeconds(activeStartedAt, livePhaseActive);

  return (
    <div className="flex items-start">
      {STEPS.map((step, idx) => {
        const status = stepStatus(step.id, activePhase);
        const completedSeconds = phaseDurations[step.id];
        let duration: string | null = null;
        if (status === "completed" && completedSeconds !== undefined) {
          duration = formatDuration(completedSeconds);
        } else if (status === "active" && livePhaseActive) {
          duration = formatDuration(liveSeconds);
        }
        return (
          <Fragment key={step.id}>
            <StepNode status={status} label={step.label} duration={duration} />
            {idx < STEPS.length - 1 ? (
              <StepConnector filled={status === "completed"} />
            ) : null}
          </Fragment>
        );
      })}
    </div>
  );
}

// ── result colour helpers ────────────────────────────────────────────────────

/** "BUY 0.82", or "NONE" when the consilium stood aside. */
function verdictText(signal: PipelineSynthSignal): string {
  if (!signal.direction) return "NONE";
  const conf = signal.confidence;
  return conf === null ? signal.direction : `${signal.direction} ${conf.toFixed(2)}`;
}

function dirClass(direction: string | null | undefined): string {
  if (!direction) return "text-muted-foreground";
  if (direction.startsWith("BUY")) return "text-emerald-500";
  if (direction.startsWith("SELL")) return "text-destructive";
  return "text-muted-foreground";
}

const SYNTH_STATUS_LABEL: Record<PipelineSynthSignal["status"], string> = {
  pending: "pending",
  executed: "executed",
  skipped_active: "skipped (active)",
  skipped_other: "skipped",
  no_trade: "no trade",
};

function synthStatusClass(status: PipelineSynthSignal["status"]): string {
  if (status === "executed") return "text-emerald-500";
  if (status === "skipped_active") return "text-amber-500";
  if (status === "skipped_other") return "text-muted-foreground";
  return "text-muted-foreground";
}

// ── modal ────────────────────────────────────────────────────────────────────

function Modal({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        className="max-h-[85vh] w-full max-w-2xl overflow-y-auto rounded-md border border-border bg-card p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-center justify-between gap-3">
          <h3 className="text-sm font-semibold">{title}</h3>
          <button
            type="button"
            className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            onClick={onClose}
            aria-label="Close"
          >
            ✕
          </button>
        </div>
        <div className="space-y-3 text-xs">{children}</div>
      </div>
    </div>
  );
}

function DetailRow({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="grid grid-cols-[120px_1fr] gap-3">
      <div className="text-muted-foreground">{label}</div>
      <div className="break-words">{value}</div>
    </div>
  );
}

// ── filter view ──────────────────────────────────────────────────────────────

function FilterCard({
  item,
  onClick,
}: {
  item: PipelineFeedItem;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="w-full rounded-md border border-border bg-muted/20 p-2 text-left text-xs hover:bg-muted/40"
    >
      <p className="line-clamp-2 font-medium">{item.title}</p>
      <div className="mt-1 flex items-center justify-between font-mono text-[10px]">
        <span className="text-muted-foreground">#{item.news_id}</span>
        <span className={dirClass(item.result)}>{item.result ?? "…"}</span>
      </div>
    </button>
  );
}

function FilterDetail({ item }: { item: PipelineFeedItem }) {
  return (
    <>
      <DetailRow label="News id" value={`#${item.news_id}`} />
      <DetailRow label="Title" value={item.title} />
      <DetailRow
        label="Snippet"
        value={
          <span className="text-muted-foreground">{item.snippet || "—"}</span>
        }
      />
      <DetailRow
        label="Filter"
        value={
          item.filter_decision ? (
            <span>
              <span className="font-mono">{item.filter_decision}</span>
              {item.filter_model ? (
                <span className="text-muted-foreground"> · {item.filter_model}</span>
              ) : null}
              {item.filter_confidence != null ? (
                <span className="text-muted-foreground">
                  {" "}
                  · conf {item.filter_confidence.toFixed(2)}
                </span>
              ) : null}
            </span>
          ) : (
            "—"
          )
        }
      />
      <DetailRow
        label="Classifier"
        value={
          item.classifier_direction ? (
            <span>
              <span className={dirClass(item.classifier_direction)}>
                {item.classifier_direction}
              </span>
              {item.classifier_confidence != null ? (
                <span className="text-muted-foreground">
                  {" "}
                  · conf {item.classifier_confidence.toFixed(2)}
                </span>
              ) : null}
              {item.asset ? (
                <span className="text-muted-foreground"> · {item.asset}</span>
              ) : null}
            </span>
          ) : (
            <span className="text-muted-foreground">not classified</span>
          )
        }
      />
      <DetailRow
        label="Final"
        value={<span className={dirClass(item.result)}>{item.result ?? "—"}</span>}
      />
    </>
  );
}

function bucketFilterItems(
  items: PipelineFeedItem[],
  assetIds: string[],
): Record<string, PipelineFeedItem[]> {
  const buckets: Record<string, PipelineFeedItem[]> = {};
  for (const id of assetIds) buckets[id] = [];
  buckets.OTHER = [];
  for (const item of items) {
    const bucket =
      item.asset && Object.prototype.hasOwnProperty.call(buckets, item.asset)
        ? buckets[item.asset]
        : buckets.OTHER;
    bucket?.push(item);
  }
  return buckets;
}

// ── synth view ───────────────────────────────────────────────────────────────

function SynthCard({
  signal,
  onClick,
}: {
  signal: PipelineSynthSignal;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="w-full rounded-md border border-border bg-muted/20 p-3 text-left hover:bg-muted/40"
    >
      <div className="flex items-center justify-between text-sm font-mono">
        <span className={dirClass(signal.direction)}>{verdictText(signal)}</span>
        <span className={`text-[10px] ${synthStatusClass(signal.status)}`}>
          {SYNTH_STATUS_LABEL[signal.status]}
        </span>
      </div>
      <div className="mt-1 text-[10px] text-muted-foreground">
        {signal.news_pack?.length ?? 0} news ·{" "}
        {signal.weighted_vote ?? "no vote"}
      </div>
    </button>
  );
}

function EmptyCard({ label }: { label: string }) {
  return (
    <div className="rounded-md border border-dashed border-border bg-card/30 p-3 text-center text-[11px] text-muted-foreground">
      {label}
    </div>
  );
}

function SynthDetail({ signal }: { signal: PipelineSynthSignal }) {
  return (
    <>
      <DetailRow
        label="Verdict"
        value={
          <span className="font-mono">
            <span className={dirClass(signal.direction)}>
              {verdictText(signal)}
            </span>
            <span className="text-muted-foreground"> · </span>
            <span className={synthStatusClass(signal.status)}>
              {SYNTH_STATUS_LABEL[signal.status]}
            </span>
          </span>
        }
      />
      <DetailRow
        label="Signal id"
        value={signal.signal_id ?? <span className="text-muted-foreground">—</span>}
      />
      <DetailRow
        label="Prices"
        value={
          signal.entry_price != null ? (
            <span className="font-mono text-[11px]">
              entry {signal.entry_price.toFixed(2)} · TP{" "}
              {signal.take_profit_price?.toFixed(2) ?? "—"} · SL{" "}
              {signal.stop_loss_price?.toFixed(2) ?? "—"}
            </span>
          ) : (
            <span className="text-muted-foreground">—</span>
          )
        }
      />
      <DetailRow
        label="Indicators"
        value={
          <span className="font-mono text-[11px]">
            RSI {signal.rsi?.toFixed(1) ?? "n/a"} · SMA{" "}
            {signal.sma?.toFixed(2) ?? "n/a"}
          </span>
        }
      />
      <DetailRow
        label="Weighted vote"
        value={
          <span className="font-mono text-[11px]">
            {signal.weighted_vote ?? "—"}
          </span>
        }
      />
      <DetailRow
        label="Rationale"
        value={
          signal.rationale ? (
            <p className="whitespace-pre-wrap leading-snug">{signal.rationale}</p>
          ) : (
            <span className="text-muted-foreground">—</span>
          )
        }
      />
      <DetailRow
        label="News pack"
        value={
          signal.news_pack && signal.news_pack.length > 0 ? (
            <ul className="space-y-1">
              {signal.news_pack.map((ref) => (
                <li key={ref.news_id} className="font-mono text-[10px]">
                  <span className={dirClass(ref.direction)}>
                    {ref.direction} {ref.confidence.toFixed(2)}
                  </span>
                  <span className="text-muted-foreground"> · #{ref.news_id}</span>
                  <span> · {ref.title}</span>
                </li>
              ))}
            </ul>
          ) : (
            <span className="text-muted-foreground">—</span>
          )
        }
      />
    </>
  );
}

// ── main component ───────────────────────────────────────────────────────────

interface PipelineProgressProps {
  progress: Progress;
}

type Drilldown =
  | { kind: "filter"; item: PipelineFeedItem }
  | { kind: "synth"; signal: PipelineSynthSignal };

export function PipelineProgress({ progress }: PipelineProgressProps) {
  const { phase, done, total, running, error, signals_created } = progress;
  // Parallel wave (slice 2): `current` is no longer set by the backend
  // during the analyzing phase — counters from `wave1` are the live signal.
  const feed = progress.feed ?? [];
  const synthSignals = progress.synth_signals ?? [];
  const wave1 = progress.wave1;
  const wave2InFlight = progress.wave2_in_flight ?? [];
  const consiliumTurns = progress.consilium_turns ?? [];
  const consiliumVerdicts = progress.consilium_verdicts ?? [];

  // Default to "synth" once the synth phase has produced anything, else
  // "filter" so the user lands on the most informative view.
  const [stage, setStage] = useState<StageId>("filter");
  const [drill, setDrill] = useState<Drilldown | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => {
    const stored = localStorage.getItem("pipeline:collapsedCols");
    if (!stored) return new Set();
    try {
      return new Set(JSON.parse(stored) as string[]);
    } catch {
      return new Set();
    }
  });

  useEffect(() => {
    localStorage.setItem(
      "pipeline:collapsedCols",
      JSON.stringify([...collapsed]),
    );
  }, [collapsed]);

  const toggleCol = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  useEffect(() => {
    if (synthSignals.length > 0) setStage("synth");
  }, [synthSignals.length]);

  if (phase === "idle") return null;

  const pct = total > 0 ? Math.round((done / total) * 100) : running ? 0 : 100;
  const barColor =
    phase === "failed"
      ? "bg-destructive"
      : phase === "done"
        ? "bg-emerald-500"
        : "bg-primary";

  // Filter view: parallel wave drops the per-item `current` slot, so feed
  // is the full source of truth.
  const allItems = feed;
  const assetColumns = buildAssetColumns(progress.classifier_assets);
  const filterBuckets = bucketFilterItems(
    allItems,
    assetColumns.filter((c) => c.id !== "OTHER").map((c) => c.id),
  );
  const synthByAsset: Record<string, PipelineSynthSignal | undefined> = {};
  for (const s of synthSignals) synthByAsset[s.asset] = s;

  return (
    <div className="rounded-md border border-border bg-card/50 p-4 space-y-3">
      <Stepper progress={progress} />
      <div className="flex items-center justify-between text-sm">
        <span className="font-medium">{PHASE_LABEL[phase]}</span>
        <span className="font-mono text-muted-foreground">
          {phase === "analyzing" && wave1
            ? `${wave1.completed}/${total} ok${wave1.failed > 0 ? `, ${wave1.failed} failed` : ""}${wave1.in_flight > 0 ? `, ${wave1.in_flight} in flight` : ""}`
            : phase === "analyzing"
              ? `${done}/${total}`
              : phase === "synthesizing" && wave2InFlight.length > 0
                ? `Synthesizing: ${wave2InFlight.join(", ")}`
                : ""}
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

      {/* stage tabs */}
      <div className="flex gap-1 border-b border-border">
        {(["filter", "synth"] as StageId[]).map((s) => {
          const active = stage === s;
          const label = s === "filter" ? "Filter / Classify" : "Synth";
          const count =
            s === "filter" ? allItems.length : synthSignals.length;
          return (
            <button
              key={s}
              type="button"
              onClick={() => setStage(s)}
              className={
                "rounded-t px-3 py-1.5 text-xs " +
                (active
                  ? "border border-b-card border-border bg-card font-medium"
                  : "text-muted-foreground hover:text-foreground")
              }
            >
              {label}
              <span className="ml-1.5 font-mono text-[10px] text-muted-foreground">
                {count}
              </span>
            </button>
          );
        })}
      </div>

      {/* per-asset columns — count grows/shrinks with classifier_assets */}
      {/* Capped at four columns: auto-fit stretched nine epics into one
          unreadable row on a wide screen. */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        {assetColumns.map((col) => {
          const isCollapsed = collapsed.has(col.id);
          const filterCount = filterBuckets[col.id]?.length ?? 0;
          const synthCount =
            stage === "synth" && col.id !== "OTHER" && synthByAsset[col.id] ? 1 : 0;
          const headerCount = stage === "filter" ? filterCount : synthCount;
          return (
            <div key={col.id} className="space-y-2">
              <button
                type="button"
                onClick={() => toggleCol(col.id)}
                title={isCollapsed ? "Expand" : "Collapse"}
                aria-expanded={!isCollapsed}
                className="flex w-full items-center justify-between text-[11px] uppercase tracking-wide text-muted-foreground hover:text-foreground"
              >
                <span className="flex items-center gap-1">
                  <span className="inline-block w-3 text-center">
                    {isCollapsed ? "▸" : "▾"}
                  </span>
                  {col.label}
                </span>
                <span className="font-mono">{headerCount}</span>
              </button>
              {isCollapsed ? null : stage === "filter" ? (
                filterCount > 0 ? (
                  <div className="space-y-1.5">
                    {(filterBuckets[col.id] ?? []).map((item) => (
                      <FilterCard
                        key={item.news_id}
                        item={item}
                        onClick={() => setDrill({ kind: "filter", item })}
                      />
                    ))}
                  </div>
                ) : (
                  <EmptyCard label="—" />
                )
              ) : col.id === "OTHER" ? (
                <EmptyCard label="(synth picks one asset)" />
              ) : synthByAsset[col.id] ? (
                <SynthCard
                  signal={synthByAsset[col.id]!}
                  onClick={() =>
                    setDrill({ kind: "synth", signal: synthByAsset[col.id]! })
                  }
                />
              ) : (
                <EmptyCard label="— none —" />
              )}
            </div>
          );
        })}
      </div>

      {running && consiliumTurns.length > 0 ? (
        <div className="rounded-md border border-border bg-muted/10 p-3">
          <LiveConsiliumFeed
            turns={consiliumTurns}
            verdicts={consiliumVerdicts}
          />
        </div>
      ) : null}

      {drill?.kind === "filter" ? (
        <Modal
          title={`Filter — #${drill.item.news_id}`}
          onClose={() => setDrill(null)}
        >
          <FilterDetail item={drill.item} />
        </Modal>
      ) : null}
      {drill?.kind === "synth" ? (
        <Modal
          title={`Synth — ${drill.signal.asset}`}
          onClose={() => setDrill(null)}
        >
          <SynthDetail signal={drill.signal} />
        </Modal>
      ) : null}
    </div>
  );
}
