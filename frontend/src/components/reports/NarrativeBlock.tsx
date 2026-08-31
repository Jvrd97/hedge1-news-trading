// [review:need-review] selfreview-05
// summary: the LLM narrative at the head of a report, or an explicit note that
// the provider did not answer and only the numbers below are available.
import { Markdown } from "@/components/Markdown";

/**
 * The narrative sits above the tables because it is the part a reader starts
 * with: six paragraphs saying what the period did, with every figure taken
 * from the tables underneath. Reading order is narrative first, evidence
 * second.
 *
 * A missing narrative is stated, not hidden. `null` means the provider was
 * asked and did not answer — the metrics were collected and stored either
 * way, and a reader who is not told would take the silence for a period with
 * nothing to say.
 */
export function NarrativeBlock({ narrative }: { narrative: string | null }) {
  if (narrative === null) {
    return (
      <p className="text-sm text-muted-foreground">
        The narrative was not assembled — the model did not answer. The metrics
        below were collected and stored regardless.
      </p>
    );
  }

  return (
    <div className="text-sm">
      <Markdown>{narrative}</Markdown>
    </div>
  );
}
