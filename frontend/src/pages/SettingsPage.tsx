import { useEffect, useState } from "react";

import {
  EFFORT_LEVELS,
  useConsiliumSettingsQuery,
  useSaveConsiliumSettings,
  type ConsiliumSettings,
  type EffortLevel,
  type SeatSettings,
} from "@/api/settings";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Aliases the CLI resolves to the current model of that family. */
const MODEL_SUGGESTIONS = [
  "claude-opus-4-8",
  "opus",
  "sonnet",
  "fable",
  "haiku",
] as const;

type SeatKey = keyof ConsiliumSettings;

const SEATS: ReadonlyArray<{ key: SeatKey; label: string; hint: string }> = [
  {
    key: "coordinator",
    label: "Coordinator",
    hint: "Opens the discussion and writes the final synthesis.",
  },
  {
    key: "analyst",
    label: "Analyst",
    hint: "Argues the trade from the news and the tape.",
  },
  {
    key: "critic",
    label: "Critic",
    hint: "Holds the veto — the seat that can kill a signal on its own.",
  },
];

function SeatEditor({
  label,
  hint,
  seat,
  onChange,
}: {
  label: string;
  hint: string;
  seat: SeatSettings;
  onChange: (next: SeatSettings) => void;
}) {
  const listId = `models-${label.toLowerCase()}`;
  return (
    <div className="space-y-2 rounded border border-border bg-card/30 p-3">
      <div>
        <div className="text-sm font-medium">{label}</div>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${listId}-model`} className="text-xs">
            Model
          </Label>
          <Input
            id={`${listId}-model`}
            list={listId}
            value={seat.model}
            className="font-mono text-xs"
            onChange={e => onChange({ ...seat, model: e.target.value })}
          />
          <datalist id={listId}>
            {MODEL_SUGGESTIONS.map(m => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </div>
        <div className="space-y-1">
          <Label className="text-xs">Thinking effort</Label>
          <div className="flex flex-wrap gap-1">
            <Button
              type="button"
              size="sm"
              variant={seat.effort === null ? "secondary" : "ghost"}
              className="h-7 px-2 text-xs"
              onClick={() => onChange({ ...seat, effort: null })}
            >
              default
            </Button>
            {EFFORT_LEVELS.map(level => (
              <Button
                key={level}
                type="button"
                size="sm"
                variant={seat.effort === level ? "secondary" : "ghost"}
                className="h-7 px-2 text-xs"
                onClick={() =>
                  onChange({ ...seat, effort: level as EffortLevel })
                }
              >
                {level}
              </Button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * Consilium configuration: which model sits in each seat and how hard it
 * thinks. Values live in the database, so a save takes effect on the next
 * tick without a redeploy; effort only reaches the Claude CLI transport
 * (OpenRouter has no such knob).
 */
export function SettingsPage() {
  const { data, isLoading, isError, error } = useConsiliumSettingsQuery();
  const save = useSaveConsiliumSettings();
  const [draft, setDraft] = useState<ConsiliumSettings | null>(null);

  // Server state seeds the form once and after every successful save.
  useEffect(() => {
    if (data) setDraft(data);
  }, [data]);

  if (isLoading || !draft) {
    return (
      <Card>
        <CardContent className="pt-6">
          <p className="text-sm text-muted-foreground">
            {isError
              ? `Failed to load: ${error instanceof Error ? error.message : "unknown error"}`
              : "Loading…"}
          </p>
        </CardContent>
      </Card>
    );
  }

  const dirty = JSON.stringify(draft) !== JSON.stringify(data);

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Consilium</CardTitle>
        <CardDescription className="text-xs">
          Model and thinking effort per seat. Saved values apply from the next
          tick; effort is passed to the Claude CLI transport only.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {SEATS.map(({ key, label, hint }) => (
          <SeatEditor
            key={key}
            label={label}
            hint={hint}
            seat={draft[key]}
            onChange={next => setDraft({ ...draft, [key]: next })}
          />
        ))}
        <div className="flex items-center gap-3">
          <Button
            type="button"
            disabled={!dirty || save.isPending}
            onClick={() => save.mutate(draft)}
          >
            {save.isPending ? "Saving…" : "Save"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            disabled={!dirty || save.isPending}
            onClick={() => data && setDraft(data)}
          >
            Reset
          </Button>
          {save.isError ? (
            <span className="text-destructive text-xs">
              {save.error instanceof Error ? save.error.message : "Save failed"}
            </span>
          ) : null}
          {save.isSuccess && !dirty ? (
            <span className="text-xs text-muted-foreground">Saved</span>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}
