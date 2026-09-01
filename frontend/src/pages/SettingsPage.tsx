// [review:need-review] apikeys-01
// summary: Settings tab — provider API keys, consilium seats, the report
// narrator model, and the job-schedule editor showing the computed next run.
import { useEffect, useState } from "react";

import {
  EFFORT_LEVELS,
  useConsiliumSettingsQuery,
  useReportSettingsQuery,
  useSaveConsiliumSettings,
  useSaveReportSettings,
  type ConsiliumSettings,
  type EffortLevel,
  type ReportSettings,
  type SeatSettings,
} from "@/api/settings";
import {
  useSaveSchedule,
  useSchedulesQuery,
  type JobSchedule,
  type ScheduleUpdate,
} from "@/api/schedules";
import { CredentialsBlock } from "@/components/settings/CredentialsBlock";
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
    key: "optimist",
    label: "Optimist",
    hint: "Argues the case for acting, and names what waiting costs.",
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
function ConsiliumCard() {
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

/** Models worth one click for the narrator; any OpenAI model id can be typed. */
const NARRATOR_MODEL_SUGGESTIONS = ["gpt-5.5", "gpt-4o-mini"] as const;

/**
 * The model that turns a report's metrics into prose. It reads only the
 * computed numbers — never a transcript, never a stored prompt — so a cheaper
 * model costs accuracy of wording, not of the statistics underneath. Saved
 * values apply to the next report, scheduled or collected by hand.
 */
function ReportNarratorCard() {
  const { data, isLoading, isError, error } = useReportSettingsQuery();
  const save = useSaveReportSettings();
  const [draft, setDraft] = useState<ReportSettings | null>(null);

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

  const dirty = draft.narrator_model !== data?.narrator_model;
  const valid = draft.narrator_model.trim().length > 0;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Report narrative</CardTitle>
        <CardDescription className="text-xs">
          Which model reads a report's metrics back as prose. It sees the
          numbers only — no transcripts, no stored prompts.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="space-y-1">
          <Label htmlFor="narrator-model" className="text-xs">
            Model
          </Label>
          <Input
            id="narrator-model"
            list="narrator-model-options"
            value={draft.narrator_model}
            className="font-mono text-xs"
            onChange={e => setDraft({ narrator_model: e.target.value })}
          />
          <datalist id="narrator-model-options">
            {NARRATOR_MODEL_SUGGESTIONS.map(m => (
              <option key={m} value={m} />
            ))}
          </datalist>
        </div>
        <div className="flex items-center gap-3">
          <Button
            type="button"
            disabled={!dirty || !valid || save.isPending}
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

/** Jobs the backend can actually run; the rest are seeded ahead of their code. */
const JOB_LABELS: Readonly<Record<string, { label: string; hint: string }>> = {
  hourly_chain: {
    label: "Hourly chain",
    hint: "Fetch news, run the consilium, place what survives. The main tick.",
  },
  daily_report: {
    label: "Daily report",
    hint: "Evening pass over the last 24 hours: metrics, then the narrative over them.",
  },
  weekly_report: {
    label: "Weekly report",
    hint: "Sunday wrap-up. Handler lands in a later slice.",
  },
};

/** Zones worth one click; any IANA name can still be typed. */
const TIMEZONE_SUGGESTIONS = ["UTC", "Europe/Berlin", "Europe/London", "America/New_York"] as const;

function formatMoment(iso: string | null): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleString();
}

function toUpdate(schedule: JobSchedule): ScheduleUpdate {
  return {
    cron_expr: schedule.cron_expr,
    timezone: schedule.timezone,
    enabled: schedule.enabled,
  };
}

function ScheduleEditor({
  schedule,
  draft,
  onChange,
  onSave,
  saving,
  errorMessage,
}: {
  schedule: JobSchedule;
  draft: ScheduleUpdate;
  onChange: (next: ScheduleUpdate) => void;
  onSave: () => void;
  saving: boolean;
  errorMessage: string | null;
}) {
  const meta = JOB_LABELS[schedule.job_name];
  const fieldId = `schedule-${schedule.job_name}`;
  const dirty = JSON.stringify(draft) !== JSON.stringify(toUpdate(schedule));

  return (
    <div className="space-y-2 rounded border border-border bg-card/30 p-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-medium">{meta?.label ?? schedule.job_name}</div>
          <p className="text-xs text-muted-foreground">{meta?.hint ?? schedule.job_name}</p>
        </div>
        <Button
          type="button"
          size="sm"
          variant={draft.enabled ? "secondary" : "ghost"}
          className="h-7 shrink-0 px-2 text-xs"
          onClick={() => onChange({ ...draft, enabled: !draft.enabled })}
        >
          {draft.enabled ? "enabled" : "disabled"}
        </Button>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <Label htmlFor={`${fieldId}-cron`} className="text-xs">
            Cron expression
          </Label>
          <Input
            id={`${fieldId}-cron`}
            value={draft.cron_expr}
            className="font-mono text-xs"
            onChange={e => onChange({ ...draft, cron_expr: e.target.value })}
          />
        </div>
        <div className="space-y-1">
          <Label htmlFor={`${fieldId}-tz`} className="text-xs">
            Time zone
          </Label>
          <Input
            id={`${fieldId}-tz`}
            list={`${fieldId}-tz-options`}
            value={draft.timezone}
            className="font-mono text-xs"
            onChange={e => onChange({ ...draft, timezone: e.target.value })}
          />
          <datalist id={`${fieldId}-tz-options`}>
            {TIMEZONE_SUGGESTIONS.map(zone => (
              <option key={zone} value={zone} />
            ))}
          </datalist>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span>Next run: {formatMoment(schedule.next_run_at)}</span>
        <span>Last run: {formatMoment(schedule.last_run_at)}</span>
      </div>
      <div className="flex items-center gap-3">
        <Button
          type="button"
          size="sm"
          disabled={!dirty || saving}
          onClick={onSave}
        >
          {saving ? "Saving…" : "Save"}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={!dirty || saving}
          onClick={() => onChange(toUpdate(schedule))}
        >
          Reset
        </Button>
        {errorMessage ? (
          <span className="text-destructive text-xs">{errorMessage}</span>
        ) : null}
      </div>
    </div>
  );
}

/**
 * Job schedules. The rows live in the database, so a save is picked up by the
 * scheduler on its next poll — no redeploy and no container restart. "Next
 * run" is computed by the backend from the cron expression read in the job's
 * own time zone, which is what keeps a local evening job at that local hour
 * across the daylight-saving switch.
 */
function SchedulesCard() {
  const { data, isLoading, isError, error } = useSchedulesQuery();
  const save = useSaveSchedule();
  const [drafts, setDrafts] = useState<Record<string, ScheduleUpdate>>({});
  const [failedJob, setFailedJob] = useState<string | null>(null);

  // Server state seeds the form once and after every successful save.
  useEffect(() => {
    if (!data) return;
    setDrafts(Object.fromEntries(data.map(row => [row.job_name, toUpdate(row)])));
  }, [data]);

  if (isLoading || !data) {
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

  const saveError =
    save.isError && save.error instanceof Error ? save.error.message : null;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">Schedules</CardTitle>
        <CardDescription className="text-xs">
          Cron expression and time zone per job. A save reaches the scheduler
          within its poll interval — no restart. A disabled job keeps its row.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {data.map(schedule => {
          const draft = drafts[schedule.job_name] ?? toUpdate(schedule);
          return (
            <ScheduleEditor
              key={schedule.job_name}
              schedule={schedule}
              draft={draft}
              onChange={next =>
                setDrafts(current => ({ ...current, [schedule.job_name]: next }))
              }
              onSave={() => {
                setFailedJob(schedule.job_name);
                save.mutate({ jobName: schedule.job_name, update: draft });
              }}
              saving={save.isPending && failedJob === schedule.job_name}
              errorMessage={failedJob === schedule.job_name ? saveError : null}
            />
          );
        })}
      </CardContent>
    </Card>
  );
}

/** The Settings tab: everything that changes behaviour without a redeploy. */
export function SettingsPage() {
  return (
    <div className="space-y-4">
      <CredentialsBlock />
      <ConsiliumCard />
      <ReportNarratorCard />
      <SchedulesCard />
    </div>
  );
}
