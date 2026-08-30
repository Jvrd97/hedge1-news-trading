#!/usr/bin/env bash
# [review:need-review] run11-night-run
# summary: live view of a running night run — current ticket, elapsed time, files the
#          session has touched, verdicts so far.
#
# `claude -p --output-format text` prints nothing until the session ends, so the run's
# own log stays empty for minutes at a time. This reads the state that DOES change
# while a session works: the ticket lifecycle, the working tree, and the result files.
#
# Usage:
#   bashs/night-watch.sh          # one snapshot
#   bashs/night-watch.sh -w [N]   # refresh every N seconds (default 20), Ctrl-C to stop

set -u
cd "$(git rev-parse --show-toplevel)" || exit 1
ROOT="$PWD"
W="$ROOT/.dsh/watcher"
ISSUES_ROOT="issues/run11"

WATCH=0; INTERVAL=20
[ "${1:-}" = "-w" ] && { WATCH=1; [ -n "${2:-}" ] && INTERVAL="$2"; }

hr() { printf '%s\n' "────────────────────────────────────────────────────────"; }

# Wall-clock age of a file, in a form a human reads without doing arithmetic.
age_of() {
  local f="$1" now mtime secs
  [ -f "$f" ] || { printf 'n/a'; return; }
  now="$(date +%s)"
  mtime="$(stat -f %m "$f" 2>/dev/null || stat -c %Y "$f" 2>/dev/null)"
  secs=$((now - mtime))
  if [ "$secs" -lt 60 ]; then printf '%ds' "$secs"
  elif [ "$secs" -lt 3600 ]; then printf '%dm %ds' $((secs / 60)) $((secs % 60))
  else printf '%dh %dm' $((secs / 3600)) $(((secs % 3600) / 60)); fi
}

snapshot() {
  local ticket id log a err n stream stream_any
  printf '%s  night run\n' "$(date '+%F %T')"
  hr

  ticket="$(find "$ISSUES_ROOT/in-work" -name '*.md' 2>/dev/null | head -1)"
  if [ -n "$ticket" ]; then
    id="$(basename "$ticket" .md)"
    # Newest by mtime, not by name: a .log from an earlier run sorts after the
    # .jsonl the current session is writing.
    log="$(ls -t "$W/logs/$id".attempt* 2>/dev/null | head -1)"
    printf 'В РАБОТЕ  %s\n' "$id"
    # Attempt history first: a ticket on its third try after two instant
    # failures looks identical to a healthy long session unless you show this.
    local n=0
    # Only this run's attempts: .log files are from before the switch to
    # stream-json and would be counted as extra attempts.
    for a in $(ls -t "$W/logs/$id".attempt* 2>/dev/null | head -4 | tail -r 2>/dev/null || ls -t "$W/logs/$id".attempt* 2>/dev/null | head -4); do
      [ -f "$a" ] || continue
      n=$((n + 1))
      local err
      # A fatal line, not any mention of the word "error" — hook_response events
      # in the stream contain it routinely.
      err="$(grep -v 'Permission ask rule' "$a" 2>/dev/null \
        | grep -m1 -oE '^Error: .{0,50}|usage limit[^"]{0,40}|rate.?limit[^"]{0,40}')"
      printf '          %-28s %8s байт, %s назад%s\n' \
        "$(basename "$a")" "$(wc -c < "$a" | tr -d ' ')" "$(age_of "$a")" \
        "${err:+  ← $err}"
    done
    [ "$n" = 0 ] && printf '          (лог ещё не создан)\n'
    printf '          текущая идёт: %s\n' "$(age_of "${log:-$W/night-$(date +%F).list}")"
    # What the session is doing right now, read out of the live stream.
    local stream
    stream="$(ls -t "$W/logs/$id".attempt*.jsonl 2>/dev/null | head -1)"
    [ -s "${stream:-}" ] && python3 - "$stream" <<'PY_TAIL'
import json, sys
tools, last_text = [], ""
for line in open(sys.argv[1], errors="replace"):
    line = line.strip()
    if not line.startswith("{"):
        continue
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    for block in (ev.get("message") or {}).get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_use":
            inp = block.get("input") or {}
            target = inp.get("file_path") or inp.get("pattern") or inp.get("command") or ""
            tools.append(f"{block.get('name','?')} {str(target)[:52]}")
        elif block.get("type") == "text" and block.get("text", "").strip():
            last_text = block["text"].strip().replace("\n", " ")[:90]
print("          последние шаги:")
for t in tools[-5:]:
    print(f"            · {t}")
if last_text:
    print(f"          говорит: {last_text}")
PY_TAIL
  else
    printf 'В РАБОТЕ  —\n'
  fi
  hr

  printf 'ПРАВКИ В ДЕРЕВЕ\n'
  local changed
  changed="$(git status --short -- backend frontend docker-compose.yml 2>/dev/null)"
  if [ -n "$changed" ]; then
    printf '%s\n' "$changed" | sed 's/^/  /'
    printf '  %s\n' "$(git diff --shortstat -- backend frontend | sed 's/^ *//')"
  else
    printf '  (пусто — сессия ещё читает код или уже закоммитила)\n'
  fi
  hr

  printf 'КОММИТЫ ЗА ПРОГОН\n'
  local start_ref
  start_ref="$(cat "$W/night-$(date +%F).start" 2>/dev/null)"
  if [ -n "$start_ref" ]; then
    git log --oneline "$start_ref..HEAD" 2>/dev/null | sed 's/^/  /' | head -10
    [ -z "$(git log --oneline "$start_ref..HEAD" 2>/dev/null)" ] && printf '  (пока нет)\n'
  else
    printf '  (прогон не запускался сегодня)\n'
  fi
  hr

  printf 'ВЕРДИКТЫ\n'
  local any=0
  for f in "$W"/results/*.json; do
    [ -f "$f" ] || break
    any=1
    python3 - "$f" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
print(f"  {d.get('id','?'):<38} {d.get('status','?'):<12} {(d.get('commit') or '')[:9]:<10} {(d.get('summary') or '')[:50]}")
if d.get('blockers'):
    print(f"      блокер: {d['blockers'][:70]}")
PY
  done
  [ "$any" = 0 ] && printf '  (пока нет)\n'
  hr

  # The account's five-hour window: at 100% sessions die in seconds with no
  # usable message, which is what stalled the first run. Overage is rejected
  # (out_of_credits), so there is no spending your way past it.
  local stream_any
  stream_any="$(ls -t "$W/logs"/*.jsonl 2>/dev/null | head -1)"
  if [ -s "${stream_any:-}" ]; then
    python3 - "$stream_any" <<'PY_QUOTA'
import json, re, sys
from datetime import datetime
util = resets = None
for line in open(sys.argv[1], errors="replace"):
    m = re.search(r'"five_hour":\{"utilization":([0-9.]+)', line)
    if m:
        util = float(m.group(1))
    r = re.search(r'"resetsAt":(\d+)', line)
    if r:
        resets = int(r.group(1))
if util is not None:
    bar = "█" * int(util * 20) + "░" * (20 - int(util * 20))
    when = datetime.fromtimestamp(resets).strftime("%H:%M") if resets else "?"
    print(f"КВОТА    {bar} {util:.0%} пятичасового окна, сброс в {when}")
PY_QUOTA
    hr
  fi

  printf 'ОЧЕРЕДЬ  '
  for d in backlog in-work in-review done; do
    printf '%s=%s  ' "$d" "$(find "$ISSUES_ROOT/$d" -name '*.md' 2>/dev/null | wc -l | tr -d ' ')"
  done
  printf '\n'
}

if [ "$WATCH" = 1 ]; then
  while true; do clear; snapshot; sleep "$INTERVAL"; done
else
  snapshot
fi
