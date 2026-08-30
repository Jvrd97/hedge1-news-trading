import { useEffect, useRef, useState } from "react";

import type {
  PipelineConsiliumTurn,
  PipelineConsiliumVerdict,
} from "@/api/signals";
import { Markdown } from "@/components/Markdown";
import { Button } from "@/components/ui/button";
import { copyText } from "@/lib/clipboard";

interface LiveConsiliumFeedProps {
  turns: PipelineConsiliumTurn[];
  verdicts: PipelineConsiliumVerdict[];
}

interface AgentTone {
  border: string;
  badge: string;
  label: string;
}

const AGENT_TONES: Record<string, AgentTone> = {
  COORDINATOR: {
    border: "border-l-blue-500",
    badge: "bg-blue-500/15 text-blue-300",
    label: "Coordinator",
  },
  ANALYST: {
    border: "border-l-purple-500",
    badge: "bg-purple-500/15 text-purple-300",
    label: "Analyst",
  },
  CRITIC: {
    border: "border-l-amber-500",
    badge: "bg-amber-500/15 text-amber-300",
    label: "Critic",
  },
};

// How long the "Copied" label stays up before reverting to "Copy".
const COPIED_FEEDBACK_MS = 1500;

function toneFor(agent: string): AgentTone {
  return (
    AGENT_TONES[agent] ?? {
      border: "border-l-muted",
      badge: "bg-muted/30 text-muted-foreground",
      label: agent,
    }
  );
}

function groupByAsset(
  turns: PipelineConsiliumTurn[],
): Map<string, PipelineConsiliumTurn[]> {
  const grouped = new Map<string, PipelineConsiliumTurn[]>();
  for (const turn of turns) {
    const bucket = grouped.get(turn.asset);
    if (bucket) bucket.push(turn);
    else grouped.set(turn.asset, [turn]);
  }
  return grouped;
}

function turnAsText(turn: PipelineConsiliumTurn): string {
  const tone = toneFor(turn.agent);
  return `#${turn.turn_idx} ${tone.label} (${turn.role}) — ${turn.asset}\n${turn.content}`;
}

/** Whole transcript as plain text, assets separated by a rule. */
function transcriptAsText(
  turns: PipelineConsiliumTurn[],
  verdicts: PipelineConsiliumVerdict[],
): string {
  const verdictLine = (asset: string) =>
    verdicts
      .filter((v) => v.asset === asset)
      .map(
        (v) =>
          `${toneFor(v.agent).label}: ${v.direction ?? "NONE"}${
            v.has_veto ? " · VETO" : ""
          }`,
      )
      .join(" | ");

  return [...groupByAsset(turns).entries()]
    .map(([asset, assetTurns]) => {
      const verdict = verdictLine(asset);
      const header = verdict ? `=== ${asset} — ${verdict} ===` : `=== ${asset} ===`;
      return [header, ...assetTurns.map(turnAsText)].join("\n\n");
    })
    .join("\n\n");
}

/** Copy button that flips to a "Copied" state for a moment after use. */
function CopyButton({
  text,
  label,
  className,
}: {
  text: string;
  label: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className={`h-6 px-2 text-[11px] font-normal ${className ?? ""}`}
      onClick={async () => {
        await copyText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), COPIED_FEEDBACK_MS);
      }}
    >
      {copied ? "Copied" : label}
    </Button>
  );
}

/**
 * Live consilium transcript (consilium-07): renders chat turns streamed into
 * the orchestrator progress snapshot while a tick is synthesizing, grouped by
 * asset, agent-toned, auto-scrolling to the newest turn. Once the tick
 * finishes the persisted DecisionSidePanel is the source of truth, so callers
 * mount this only while `running`.
 */
export function LiveConsiliumFeed({ turns, verdicts }: LiveConsiliumFeedProps) {
  const tailRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    tailRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  if (turns.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        Consilium has not started this tick.
      </p>
    );
  }

  const verdictsByAsset = new Map<string, PipelineConsiliumVerdict[]>();
  for (const v of verdicts) {
    const bucket = verdictsByAsset.get(v.asset);
    if (bucket) bucket.push(v);
    else verdictsByAsset.set(v.asset, [v]);
  }

  return (
    <section className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs uppercase tracking-wide text-muted-foreground">
          Live consilium ({turns.length})
        </div>
        <CopyButton
          text={transcriptAsText(turns, verdicts)}
          label="Copy all"
        />
      </div>
      <div className="max-h-80 space-y-6 overflow-y-auto pr-1">
        {[...groupByAsset(turns).entries()].map(([asset, assetTurns]) => {
          const assetVerdicts = verdictsByAsset.get(asset) ?? [];
          return (
            <div key={asset} className="space-y-3">
              <div className="sticky top-0 z-10 flex items-center gap-2 border-b bg-background/95 py-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground backdrop-blur">
                <span className="text-foreground">{asset}</span>
                {assetVerdicts.map((v) => {
                  const tone = toneFor(v.agent);
                  return (
                    <span
                      key={`${v.agent}-verdict`}
                      className={`rounded px-1.5 py-0.5 font-mono ${tone.badge}`}
                      title={`${tone.label} verdict`}
                    >
                      {v.direction ?? "NONE"}
                      {v.has_veto ? " · VETO" : ""}
                    </span>
                  );
                })}
                <CopyButton
                  text={transcriptAsText(assetTurns, assetVerdicts)}
                  label="Copy"
                  className="ml-auto"
                />
              </div>
              <ol className="space-y-3">
                {assetTurns.map((t) => {
                  const tone = toneFor(t.agent);
                  return (
                    <li
                      key={`${t.asset}-${t.agent}-${t.turn_idx}`}
                      className={`rounded-md border border-l-4 bg-muted/20 text-xs ${tone.border}`}
                    >
                      <div className="flex items-center gap-2 border-b px-3 py-1.5 font-mono text-muted-foreground">
                        <span>#{t.turn_idx}</span>
                        <span className={`rounded px-1.5 py-0.5 ${tone.badge}`}>
                          {tone.label}
                        </span>
                        <span>· {t.role}</span>
                        <CopyButton
                          text={turnAsText(t)}
                          label="Copy"
                          className="ml-auto"
                        />
                      </div>
                      <div className="px-3 py-2">
                        <Markdown>{t.content}</Markdown>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>
          );
        })}
        <div ref={tailRef} />
      </div>
    </section>
  );
}
