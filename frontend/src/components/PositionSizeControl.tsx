// [review:need-review] risk-position-pct-ui
// summary: dashboard control for the share of equity each trade may commit,
// shown as a percent and saved as the fraction the backend sizes with.
import { useEffect, useState } from "react";

import {
  MAX_POSITION_PCT,
  useRiskSettingsQuery,
  useSaveRiskSettings,
} from "@/api/settings";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const PERCENT = 100;
const FRACTION_DECIMALS = 4;

function toPercentText(fraction: string): string {
  return String(Number((Number(fraction) * PERCENT).toFixed(2)));
}

/** Parsed percent in (0, MAX_POSITION_PCT], or null when the text is not one. */
function parsePercent(text: string): number | null {
  const value = Number(text.replace(",", "."));
  if (!Number.isFinite(value) || value <= 0 || value > MAX_POSITION_PCT) return null;
  return value;
}

export function PositionSizeControl({ equity }: { equity: number | null }) {
  const { data } = useRiskSettingsQuery();
  const save = useSaveRiskSettings();
  const [text, setText] = useState("");

  useEffect(() => {
    if (data) setText(toPercentText(data.position_pct));
  }, [data]);

  const percent = parsePercent(text);
  const stored = data ? toPercentText(data.position_pct) : null;
  const dirty = percent !== null && stored !== null && String(percent) !== stored;
  const budget = percent !== null && equity !== null ? (equity * percent) / PERCENT : null;

  return (
    <div className="space-y-1.5 border-t border-border pt-3">
      <div className="flex items-center justify-between gap-2">
        <label
          htmlFor="position-pct"
          className="text-xs uppercase text-muted-foreground"
        >
          Per trade, % of equity
        </label>
        <div className="flex items-center gap-2">
          <Input
            id="position-pct"
            inputMode="decimal"
            value={text}
            onChange={event => setText(event.target.value)}
            aria-invalid={percent === null}
            className="h-7 w-20 text-right font-mono text-sm"
          />
          <Button
            size="sm"
            className="h-7 text-[11px]"
            disabled={!dirty || save.isPending}
            onClick={() =>
              percent !== null &&
              save.mutate({
                position_pct: (percent / PERCENT).toFixed(FRACTION_DECIMALS),
              })
            }
          >
            {save.isPending ? "Saving…" : "Save"}
          </Button>
        </div>
      </div>
      <p className="text-[11px] text-muted-foreground">
        {percent === null
          ? `Enter a value above 0 and up to ${MAX_POSITION_PCT}.`
          : budget !== null
            ? `Up to €${budget.toFixed(2)} of margin per trade, scaled down by the signal's confidence.`
            : "Scaled down by the signal's confidence."}
      </p>
      {save.isError && (
        <p className="text-[11px] text-red-400">{save.error.message}</p>
      )}
    </div>
  );
}
