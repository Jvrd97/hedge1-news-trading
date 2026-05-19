import type {
  ChartConsiliumTurn,
  ChartConsiliumVerdict,
} from "@/api/chart";

interface ConsiliumTranscriptProps {
  turns: ChartConsiliumTurn[];
  verdicts: ChartConsiliumVerdict[];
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
            {verdicts.map((v) => (
              <li key={v.agent} className="grid grid-cols-[auto_1fr] gap-x-3">
                <span className="text-muted-foreground">{v.agent}</span>
                <span>
                  {v.direction ?? "NONE"}
                  {v.confidence !== null ? ` · ${v.confidence}` : ""}
                  {v.has_veto ? " · VETO" : ""}
                </span>
              </li>
            ))}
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
            {turns.map((t) => (
              <li
                key={`${t.agent}-${t.turn_idx}`}
                className="text-xs border-l-2 border-muted pl-2"
              >
                <div className="font-mono text-muted-foreground">
                  #{t.turn_idx} · {t.agent} · {t.role} · {t.model}
                </div>
                <pre className="whitespace-pre-wrap break-words font-mono mt-1 text-foreground/80">
                  {t.content}
                </pre>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
