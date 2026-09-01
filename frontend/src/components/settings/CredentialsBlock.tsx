// [review:need-review] apikeys-01
// summary: Settings block for the five provider keys — password fields over a
// mask, per-key verify, explicit erase, and a warning over the broker pair.
import { useState } from "react";

import {
  CREDENTIAL_NAMES,
  useCredentialsQuery,
  useSaveCredentials,
  useVerifyCredential,
  type Credential,
  type CredentialName,
  type CredentialSource,
  type Verification,
} from "@/api/settings";
import { ApiError } from "@/api/client";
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

interface CredentialMeta {
  label: string;
  hint: string;
  /** Broker keys reach a funded account; they get their own warning. */
  broker: boolean;
}

const META: Record<CredentialName, CredentialMeta> = {
  capital_com_api_key: {
    label: "Capital.com API key",
    hint: "Reaches the trading account this deployment is pointed at.",
    broker: true,
  },
  capital_com_password: {
    label: "Capital.com password",
    hint: "Paired with the API key; the broker rejects one without the other.",
    broker: true,
  },
  openai_api_key: {
    label: "OpenAI API key",
    hint: "Filter, classifier and the report narrator.",
    broker: false,
  },
  openrouter_api_key: {
    label: "OpenRouter API key",
    hint: "The consilium seats that are not served by the Claude CLI.",
    broker: false,
  },
  current_api_key: {
    label: "Currents API key",
    hint: "The news feed phase 0 pulls from.",
    broker: false,
  },
};

const SOURCE_LABEL: Record<CredentialSource, string> = {
  database: "stored here",
  env: "from .env",
  unset: "not set",
};

/** A short, non-technical reading of a verify result. */
function verdictTone(verification: Verification): string {
  switch (verification.verdict) {
    case "valid":
      return "text-xs text-emerald-600 dark:text-emerald-400";
    case "invalid":
      return "text-destructive text-xs";
    default:
      return "text-xs text-muted-foreground";
  }
}

interface RowProps {
  credential: Credential;
  value: string;
  cleared: boolean;
  disabled: boolean;
  onChange: (value: string) => void;
  onToggleClear: () => void;
}

function CredentialRow({
  credential,
  value,
  cleared,
  disabled,
  onChange,
  onToggleClear,
}: RowProps) {
  const meta = META[credential.name];
  const verify = useVerifyCredential();
  const fieldId = `credential-${credential.name}`;

  return (
    <div className="space-y-2 rounded border border-border bg-card/30 p-3">
      <div className="flex items-baseline justify-between gap-2">
        <div>
          <div className="text-sm font-medium">{meta.label}</div>
          <p className="text-xs text-muted-foreground">{meta.hint}</p>
        </div>
        <span className="shrink-0 text-xs text-muted-foreground">
          {credential.is_set ? credential.mask : "—"}{" "}
          <span className="opacity-70">
            ({SOURCE_LABEL[credential.source]})
          </span>
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Label htmlFor={fieldId} className="sr-only">
          {meta.label}
        </Label>
        <Input
          id={fieldId}
          type="password"
          autoComplete="new-password"
          spellCheck={false}
          className="min-w-0 flex-1 font-mono text-xs"
          placeholder={
            cleared
              ? "will be erased on save"
              : credential.is_set
                ? "leave blank to keep the current value"
                : "not set"
          }
          value={value}
          disabled={disabled || cleared}
          onChange={event => onChange(event.target.value)}
        />
        <Button
          type="button"
          variant="ghost"
          className="h-8 px-2 text-xs"
          disabled={!credential.is_set || verify.isPending}
          onClick={() => verify.mutate(credential.name)}
        >
          {verify.isPending ? "Checking…" : "Check"}
        </Button>
        <Button
          type="button"
          variant="ghost"
          className="h-8 px-2 text-xs"
          disabled={disabled || (!credential.is_set && !cleared)}
          onClick={onToggleClear}
        >
          {cleared ? "Keep" : "Erase"}
        </Button>
      </div>

      {verify.data ? (
        <p className={verdictTone(verify.data)}>{verify.data.detail}</p>
      ) : null}
      {verify.isError ? (
        <p className="text-destructive text-xs">
          {verify.error instanceof Error
            ? verify.error.message
            : "Check failed"}
        </p>
      ) : null}
    </div>
  );
}

/**
 * The credentials panel.
 *
 * Three rules the form has to make visible, because getting any of them wrong
 * costs real money: a blank field keeps the stored value rather than erasing
 * it, erasing is its own control, and a key that came from `.env` stays in
 * charge until something is typed over it.
 */
export function CredentialsBlock() {
  const { data, isLoading, isError, error } = useCredentialsQuery();
  const save = useSaveCredentials();
  const [values, setValues] = useState<Partial<Record<CredentialName, string>>>(
    {},
  );
  const [cleared, setCleared] = useState<CredentialName[]>([]);

  if (isLoading) {
    return (
      <Card>
        <CardContent className="pt-6">
          <p className="text-sm text-muted-foreground">Loading…</p>
        </CardContent>
      </Card>
    );
  }

  // 403 is the gate answering, not a failure: the panel is deliberately absent
  // on a deployment without Basic Auth, and saying so beats an error banner.
  // The status comes off ApiError — the body carries FastAPI's `detail`, which
  // never mentions the code, so reading the message would never match.
  if (isError || !data) {
    const message = error instanceof Error ? error.message : "unknown error";
    const gated = error instanceof ApiError && error.status === 403;
    return (
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">API keys</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            {gated
              ? "Available only while HTTP Basic is switched on. Set BASIC_AUTH_USER and BASIC_AUTH_PASSWORD, then reload."
              : `Failed to load: ${message}`}
          </p>
        </CardContent>
      </Card>
    );
  }

  const typed = Object.entries(values).filter(([, v]) => v).length;
  const dirty = typed > 0 || cleared.length > 0;

  const onSave = () => {
    const written = Object.fromEntries(
      Object.entries(values).filter(([, v]) => v),
    ) as Partial<Record<CredentialName, string>>;
    save.mutate(
      { values: written, clear: cleared },
      {
        onSuccess: () => {
          setValues({});
          setCleared([]);
        },
      },
    );
  };

  const byName = new Map(data.credentials.map(c => [c.name, c]));

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">API keys</CardTitle>
        <CardDescription className="text-xs">
          Entered here, encrypted in the database, applied without a restart. A
          key stored here overrides the same key in <code>.env</code>; a blank
          field keeps what is already stored.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {!data.master_key_configured ? (
          <p className="text-destructive rounded border border-destructive/40 p-2 text-xs">
            CREDENTIALS_MASTER_KEY is not set, so nothing can be stored or read
            back. Set it in the deployment environment and restart.
          </p>
        ) : null}

        <p className="rounded border border-amber-500/40 bg-amber-500/5 p-2 text-xs text-amber-700 dark:text-amber-400">
          The two Capital.com fields below reach a live trading account. Check
          which account this deployment points at before replacing them.
        </p>

        {CREDENTIAL_NAMES.map(name => {
          const credential = byName.get(name);
          if (!credential) return null;
          return (
            <CredentialRow
              key={name}
              credential={credential}
              value={values[name] ?? ""}
              cleared={cleared.includes(name)}
              disabled={save.isPending || !data.master_key_configured}
              onChange={next => setValues(current => ({ ...current, [name]: next }))}
              onToggleClear={() =>
                setCleared(current =>
                  current.includes(name)
                    ? current.filter(other => other !== name)
                    : [...current, name],
                )
              }
            />
          );
        })}

        <div className="flex items-center gap-3">
          <Button
            type="button"
            disabled={!dirty || save.isPending}
            onClick={onSave}
          >
            {save.isPending ? "Saving…" : "Save"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            disabled={!dirty || save.isPending}
            onClick={() => {
              setValues({});
              setCleared([]);
            }}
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
