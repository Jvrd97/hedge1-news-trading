// [review:need-review] news-themes
// summary: admin card for news themes — sector/macro shocks with their own
// Currents queries and a basket of epics; list, toggle, edit, create, delete
import { useEffect, useState } from "react";

import {
  useDeleteNewsThemeMutation,
  useNewsThemesQuery,
  useSaveNewsThemeMutation,
  type DirectionHint,
  type NewsTheme,
  type NewsThemeInput,
} from "@/api/newsThemes";
import { Badge } from "@/components/ui/badge";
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
import { Textarea } from "@/components/ui/textarea";

const EMPTY_THEME: NewsThemeInput = {
  name: "",
  description: "",
  search_terms: "",
  epics: [],
  direction_hint: null,
  enabled: true,
};

// Editing state: closed, a new theme, or an existing one by id.
type Editing =
  | { kind: "closed" }
  | { kind: "new" }
  | { kind: "existing"; theme: NewsTheme };

function toInput(theme: NewsTheme): NewsThemeInput {
  const { id: _id, ...rest } = theme;
  return rest;
}

function parseEpics(raw: string): string[] {
  return raw
    .split(",")
    .map((e) => e.trim().toUpperCase())
    .filter((e) => e.length > 0);
}

function parseDirection(raw: string): DirectionHint | null {
  return raw === "BUY" || raw === "SELL" ? raw : null;
}

export function NewsThemesCard({ tradeable }: { tradeable: ReadonlySet<string> }) {
  const { data, isLoading, isError, error } = useNewsThemesQuery();
  const save = useSaveNewsThemeMutation();
  const [editing, setEditing] = useState<Editing>({ kind: "closed" });
  const themes = data ?? [];

  const toggle = (theme: NewsTheme) => {
    if (save.isPending) return;
    save.mutate({ id: theme.id, theme: { ...toInput(theme), enabled: !theme.enabled } });
  };

  return (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-2">
          <div>
            <CardTitle>News themes</CardTitle>
            <CardDescription>
              Sector and macro shocks searched every tick on their own terms. A
              story that advances a theme counts as relevant even when it names
              no instrument; the classifier picks from the theme's basket.
              Basket members that are not tradeable are ignored.
            </CardDescription>
          </div>
          <Button size="sm" variant="outline" onClick={() => setEditing({ kind: "new" })}>
            New theme
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-2">
        {isLoading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
        {isError ? (
          <p className="text-destructive text-sm">
            Failed to load themes: {error instanceof Error ? error.message : "unknown error"}
          </p>
        ) : null}
        {save.isError && editing.kind === "closed" ? (
          <p className="text-destructive text-sm">Save failed: {save.error.message}</p>
        ) : null}
        {themes.map((theme) => (
          <div
            key={theme.id}
            role="button"
            tabIndex={0}
            onClick={() => setEditing({ kind: "existing", theme })}
            onKeyDown={(e) => {
              if (e.key === "Enter") setEditing({ kind: "existing", theme });
            }}
            className={[
              "flex items-start justify-between gap-3 rounded border px-3 py-2 text-sm cursor-pointer transition-colors",
              theme.enabled
                ? "border-green-700 bg-green-950/30 hover:bg-green-900/40"
                : "border-border bg-card hover:bg-accent",
            ].join(" ")}
            title={theme.search_terms || "no search terms"}
          >
            <div className="min-w-0 flex-1 space-y-1">
              <div className="flex items-center gap-2">
                <span className="font-medium truncate">{theme.name}</span>
                {theme.direction_hint ? (
                  <Badge variant={theme.direction_hint === "BUY" ? "success" : "destructive"}>
                    {theme.direction_hint}
                  </Badge>
                ) : null}
              </div>
              <div className="flex flex-wrap gap-1">
                {theme.epics.map((epic) => (
                  <span
                    key={epic}
                    className={[
                      "font-mono text-[11px] rounded px-1",
                      tradeable.has(epic)
                        ? "bg-emerald-500/15 text-emerald-300"
                        : "text-muted-foreground line-through",
                    ].join(" ")}
                    title={tradeable.has(epic) ? "tradeable" : "not tradeable — ignored"}
                  >
                    {epic}
                  </span>
                ))}
              </div>
            </div>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                toggle(theme);
              }}
              disabled={save.isPending}
              aria-pressed={theme.enabled}
              title="Toggle theme"
              className="cursor-pointer"
            >
              <Badge variant={theme.enabled ? "success" : "secondary"}>
                {theme.enabled ? "ON" : "OFF"}
              </Badge>
            </button>
          </div>
        ))}
        {!isLoading && themes.length === 0 ? (
          <p className="text-sm text-muted-foreground">No themes yet.</p>
        ) : null}
      </CardContent>
      {editing.kind !== "closed" ? (
        <ThemeDialog
          key={editing.kind === "existing" ? editing.theme.id : "new"}
          editing={editing}
          onClose={() => setEditing({ kind: "closed" })}
        />
      ) : null}
    </Card>
  );
}

function ThemeDialog({
  editing,
  onClose,
}: {
  editing: Exclude<Editing, { kind: "closed" }>;
  onClose: () => void;
}) {
  const save = useSaveNewsThemeMutation();
  const remove = useDeleteNewsThemeMutation();
  const initial = editing.kind === "existing" ? toInput(editing.theme) : EMPTY_THEME;
  const [name, setName] = useState(initial.name);
  const [description, setDescription] = useState(initial.description);
  const [terms, setTerms] = useState(initial.search_terms);
  const [epics, setEpics] = useState(initial.epics.join(", "));
  const [direction, setDirection] = useState<string>(initial.direction_hint ?? "");
  const [enabled, setEnabled] = useState(initial.enabled);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // `mutate` with onSuccess: a failed save keeps the dialog open and shows
  // the error below instead of rejecting into nowhere.
  const handleSave = () => {
    save.mutate(
      {
        id: editing.kind === "existing" ? editing.theme.id : null,
        theme: {
          name: name.trim(),
          description,
          search_terms: terms,
          epics: parseEpics(epics),
          direction_hint: parseDirection(direction),
          enabled,
        },
      },
      { onSuccess: onClose },
    );
  };

  const handleDelete = () => {
    if (editing.kind !== "existing") return;
    if (!window.confirm(`Delete theme “${editing.theme.name}”?`)) return;
    remove.mutate({ id: editing.theme.id }, { onSuccess: onClose });
  };

  const failure = save.error ?? remove.error;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        className="w-full max-w-lg mx-4 max-h-[90dvh] overflow-y-auto rounded-lg border border-border bg-card p-5 shadow-xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="text-lg font-semibold">
          {editing.kind === "existing" ? "Edit theme" : "New theme"}
        </h2>

        <div className="space-y-2">
          <Label htmlFor="theme-name">Name</Label>
          <Input
            id="theme-name"
            value={name}
            placeholder="e.g. AI disrupts proprietary software"
            onChange={(e) => setName(e.target.value)}
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="theme-description">What the shock is and how it moves the basket</Label>
          <Textarea
            id="theme-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="theme-terms">Currents search terms (comma-separated, one query each)</Label>
          <Input
            id="theme-terms"
            value={terms}
            placeholder="e.g. AI rewrite software, AI coding agents replace SaaS"
            onChange={(e) => setTerms(e.target.value)}
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="theme-epics">Basket (epics, most exposed first)</Label>
          <Input
            id="theme-epics"
            value={epics}
            placeholder="e.g. ADBE, CRM, ORCL"
            onChange={(e) => setEpics(e.target.value)}
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="theme-direction">Typical effect on the basket</Label>
          <select
            id="theme-direction"
            value={direction}
            onChange={(e) => setDirection(e.target.value)}
            className="w-full rounded border border-border bg-background px-2 py-1 text-sm"
          >
            <option value="">Depends on the story</option>
            <option value="BUY">BUY</option>
            <option value="SELL">SELL</option>
          </select>
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-border pt-3">
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant={enabled ? "default" : "outline"}
              size="sm"
              onClick={() => setEnabled((v) => !v)}
            >
              {enabled ? "Enabled" : "Disabled"}
            </Button>
            {editing.kind === "existing" ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={handleDelete}
                disabled={remove.isPending}
              >
                {remove.isPending ? "Deleting…" : "Delete"}
              </Button>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={handleSave}
              disabled={name.trim() === "" || save.isPending}
            >
              {save.isPending ? "Saving…" : "Save"}
            </Button>
          </div>
        </div>

        {failure ? <p className="text-destructive text-xs">{failure.message}</p> : null}
      </div>
    </div>
  );
}
