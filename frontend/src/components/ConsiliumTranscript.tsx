import type {
  ChartConsiliumTurn,
  ChartConsiliumVerdict,
} from "@/api/chart";
import { Markdown } from "@/components/Markdown";

interface ConsiliumTranscriptProps {
  turns: ChartConsiliumTurn[];
  verdicts: ChartConsiliumVerdict[];
}

interface AgentTone {
  border: string;
  badge: string;
  label: string;
}

const AGENT_TONES: Record<string, AgentTone> = {
  COORDINATOR: {
    border: "border-blue-500",
    badge: "bg-blue-500/15 text-blue-300",
    label: "Coordinator",
  },
  ANALYST: {
    border: "border-purple-500",
    badge: "bg-purple-500/15 text-purple-300",
    label: "Analyst",
  },
  CRITIC: {
    border: "border-amber-500",
    badge: "bg-amber-500/15 text-amber-300",
    label: "Critic",
  },
  // Legacy seats from pre-stage-3 runs (GPT/DeepSeek/Gemini) fall back to the
  // default tone — kept implicit so historical transcripts still render.
};

const DEFAULT_TONE: AgentTone = {
  border: "border-muted",
  badge: "bg-muted/30 text-muted-foreground",
  label: "Agent",
};

function toneFor(agent: string): AgentTone {
  return AGENT_TONES[agent] ?? { ...DEFAULT_TONE, label: agent };
}

/**
 * Renders the consilium turn-loop transcript + verdict list for one synthesis.
 *
 * Scaffold for consilium-02 — a single GPT analyst produces one turn + one
 * verdict; later slices fan out to multiple agents and the same component
 * renders the longer transcript without changes to the layout.
 */
export function ConsiliumTranscript({
  turns,
  verdicts,
}: ConsiliumTranscriptProps) {
  return (
    <div className="space-y-3">
      {verdicts.length === 0 ? null : (
        <section>
          <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
            Verdicts
          </div>
          <ul className="space-y-1 text-xs font-mono">
            {verdicts.map((v) => {
              const tone = toneFor(v.agent);
              return (
                <li
                  key={v.agent}
                  className="grid grid-cols-[auto_1fr] gap-x-3 items-center"
                >
                  <span
                    className={`px-1.5 py-0.5 rounded ${tone.badge}`}
                  >
                    {tone.label}
                  </span>
                  <span>
                    {v.direction ?? "NONE"}
                    {v.confidence !== null ? ` · ${v.confidence}` : ""}
                    {v.has_veto ? " · VETO" : ""}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      )}
      <section>
        <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
          Transcript ({turns.length})
        </div>
        {turns.length === 0 ? (
          <p className="text-xs text-muted-foreground">No turns recorded.</p>
        ) : (
          <ol className="space-y-2">
            {turns.map((t) => {
              const tone = toneFor(t.agent);
              return (
                <li
                  key={`${t.agent}-${t.turn_idx}`}
                  className={`text-xs border-l-2 ${tone.border} pl-2`}
                >
                  <div className="font-mono text-muted-foreground flex items-center gap-2">
                    <span>#{t.turn_idx}</span>
                    <span
                      className={`px-1.5 py-0.5 rounded ${tone.badge}`}
                    >
                      {tone.label}
                    </span>
                    <span>· {t.role} · {t.model}</span>
                  </div>
                  <div className="mt-1">
                    <Markdown>{t.content}</Markdown>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </section>
    </div>
  );
}
