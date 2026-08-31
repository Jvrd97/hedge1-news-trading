// [review:need-review] selfreview-04
// summary: the placeholder for a metric group an older report predates — not
// collected then, which is a different fact from collected and empty.
/**
 * A group missing from an older report is "not collected then", not "empty".
 *
 * Reports written by earlier slices sit in the same table without the groups
 * added later. Showing them an empty table would claim the period had nothing
 * to report; it had nobody to count it.
 */
export function NotCollected() {
  return (
    <p className="text-sm text-muted-foreground">
      Collected before this group existed. Collect the period again to fill it in.
    </p>
  );
}
