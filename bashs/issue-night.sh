#!/usr/bin/env bash
# [review:need-review] run11-night-run
# summary: unattended night run — collect actionable backlog tickets, drive one headless
#          Claude session per ticket, move each through backlog → in-work → in-review/done.
#
# Ported from MyProj/alv (bashs/issue-night.sh + issue-watcher.sh) and reduced to what
# hedge1 actually has: no issue-loop.js workflow, no swarm board, no doc-graph. The
# ticket lifecycle, the AFK/blocked_by filters, the handoff-between-attempts protocol
# and the per-ticket result file are kept — those are the parts that make the run
# survivable overnight.
#
# Usage:
#   bashs/issue-night.sh collect                    # build the list, print it, change nothing
#   bashs/issue-night.sh run [-n MAX] [-r RETRIES] [-b USD] [--skip-perms] [--dry-run]
#   bashs/issue-night.sh status                     # what finished, what is stuck
#
#   -n  cap on tickets this run (default 6)
#   -r  attempts per ticket including resumes (default 3)
#   -b  --max-budget-usd per session (default 15)
#   --skip-perms  pass --dangerously-skip-permissions instead of acceptEdits
#   --dry-run     print the prompt for the first ticket and exit
#
# Sessions run STRICTLY ONE AT A TIME. hedge1 has a single Alembic chain and shared
# Protocols in analysis/api.py: two agents editing them in parallel produce conflicting
# migrations and a broken import graph. This is a deliberate departure from the alv
# original, which runs -j 5 across independent services.
#
# Candidate = issues/run11/{backlog,in-work}/*.md whose Type is AFK (or absent) and whose
# every "Blocked by" id already sits in done/ or in-review/.
#
# State under .dsh/watcher/ (gitignored):
#   handoff/<id>.md    recap written by the session before it stops (context full, API error)
#   results/<id>.json  final status: PASS | BLOCKED | NEEDS_HUMAN | CONTINUE
#   logs/<id>.attemptN.log
#   summary.tsv        one line per finished ticket

set -u
cd "$(git rev-parse --show-toplevel)" || exit 1
ROOT="$PWD"
ISSUES_ROOT="issues/run11"
W="$ROOT/.dsh/watcher"
mkdir -p "$W"/{handoff,results,logs}
DATE="$(date +%F)"
LIST="$W/night-$DATE.list"
START_REF_FILE="$W/night-$DATE.start"

CMD="${1:-}"; shift || true
MAX=6; RETRIES=3; BUDGET=15; DRY=0
PERM_FLAGS=(--permission-mode acceptEdits)
while [ $# -gt 0 ]; do
  case "$1" in
    -n) MAX="$2"; shift 2 ;;
    -r) RETRIES="$2"; shift 2 ;;
    -b) BUDGET="$2"; shift 2 ;;
    --skip-perms) PERM_FLAGS=(--dangerously-skip-permissions); shift ;;
    --dry-run) DRY=1; shift ;;
    *) shift ;;
  esac
done

log() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }

issue_id() { basename "$1" .md; }

# Tickets carry a markdown header (`**Type**: AFK`), not YAML frontmatter.
fm() {
  local f="$1" label="$2"
  grep -m1 -iE "^(- )?\*\*${label}\*\*:" "$f" 2>/dev/null | sed 's/^[^:]*: *//' | tr -d '\r'
}

norm_type() { printf '%s' "$1" | awk '{print $1}' | tr -d '[](),.' ; }

# "run11-01, run11-03" / "run11-01 (нужна колонка name)" / "—" all parse to ids.
dep_ids() {
  printf '%s\n' "$1" | sed 's/([^)]*)//g' | tr '[];,' '    ' | tr ' ' '\n' | while read -r tok; do
    tok="$(printf '%s' "$tok" | tr -d '#')"
    case "$tok" in
      ''|none|None|NONE|нет|-|—) continue ;;
      */*) continue ;;
    esac
    printf '%s\n' "$tok" | grep -qE '^[A-Za-z][A-Za-z0-9._-]*[0-9A-Za-z]$' && printf '%s ' "$tok"
  done
}

resolved() {
  local id
  for id in $(dep_ids "$1"); do
    find "$ISSUES_ROOT/done" "$ISSUES_ROOT/in-review" \
      \( -name "$id-*.md" -o -name "$id.md" \) 2>/dev/null | grep -q . || return 1
  done
  return 0
}

collect() {
  : > "$LIST"
  local f type deps n=0
  while IFS= read -r f; do
    [ "$n" -ge "$MAX" ] && break
    type="$(norm_type "$(fm "$f" 'Type')")"
    [ -n "$type" ] && [ "$type" != "AFK" ] && continue
    deps="$(fm "$f" 'Blocked by')"
    [ -n "$deps" ] && ! resolved "$deps" && continue
    # A ticket that already holds a final verdict is done unless the human deletes it.
    [ -f "$W/results/$(issue_id "$f").json" ] && continue
    echo "$ROOT/$f" >> "$LIST"
    n=$((n + 1))
  done < <(find "$ISSUES_ROOT/backlog" "$ISSUES_ROOT/in-work" -name "*.md" 2>/dev/null | sort)
  log "collected $(wc -l < "$LIST" | tr -d ' ') tickets → $LIST"
  sed "s|$ROOT/||" "$LIST"
}

move_ticket() {  # <path> <dest-dir>
  local issue="$1" dest_dir="$2" rel dest
  rel="${issue#"$ROOT"/}"
  case "$rel" in */in-work/*) ;; *) return 0 ;; esac
  dest="$(printf '%s' "$rel" | sed "s|/in-work/|/$dest_dir/|")"
  mkdir -p "$(dirname "$ROOT/$dest")"
  mv "$issue" "$ROOT/$dest" 2>/dev/null && log "[$(issue_id "$issue")] → $dest_dir/"
}

build_prompt() {
  local issue="$1" id="$2" handoff="$3" mode="$4"
  cat <<EOF
Ты ведёшь РОВНО ОДИН тикет без участия человека: $issue (id: $id).
Репо: $ROOT. Работай из корня репо, cwd не меняй, worktree не создавай, push не делай.

ШАГ 0. Если существует $handoff — прочитай его первым: это конспект предыдущей сессии
по этому же тикету. Продолжай с описанного места, не начинай заново (сверься с git status).
$( [ "$mode" = resume ] && echo "Эта сессия — продолжение после обрыва. Сначала проверь рабочее дерево, потом продолжай." )

ШАГ 1. Прочитай тикет и правила проекта (.claude/CLAUDE.md). Ключевое:
- TDD обязательна для бизнес-логики: сначала падающий тест, потом реализация;
- Python: type hints везде, mypy --strict чисто, ruff, builtin generics, uv (не pip);
- SQLAlchemy 2.0 Mapped[]/mapped_column; миграции Alembic, применённые не редактировать;
- никаких magic numbers, закомментированного кода, except: pass без обоснования;
- в каждый тронутый файл кода — заголовок «# [review:need-review] $id» и строка summary;
- документация и комментарии по-английски в коде, доки проекта по-русски.

ШАГ 2. Реализуй тикет целиком: схема → сервис → API → UI → тесты, если тикет их требует.
Разбираться в коде обязательно: файлы и строки в тикете — подсказка, а не истина,
проверяй их перед правкой. Если тикет содержит пометку «ОШИБКА АУДИТА» — этот пункт не делать.

ШАГ 3. Прогони проверки и не оставляй красное:
  cd backend && uv run ruff check src tests && uv run mypy --strict src
Тесты требуют Docker (testcontainers). Если демон недоступен — запусти то, что можно,
и явно напиши в отчёте, что не проверено.

ШАГ 4. Один коммит: «fix(<область>): <короткий заголовок>» с телом, объясняющим ПРИЧИНУ,
и строкой «Closes $id». Не пушить.

ШАГ 5. Запиши вердикт в $W/results/$id.json строго в форме:
{"id":"$id","status":"PASS|BLOCKED|NEEDS_HUMAN|CONTINUE","commit":"<хеш или пусто>",
 "summary":"<что сделано, одна-две строки>","files":["<путь>"],
 "blockers":"<чего не хватило, или пусто>","unverified":"<что не проверено, или пусто>"}
  * PASS — тикет закрыт, коммит есть, проверки зелёные;
  * BLOCKED — упёрся в чужой незакрытый тикет или отсутствующий доступ;
  * NEEDS_HUMAN — нужно решение человека (контракт, деньги, прод);
  * CONTINUE — работа начата, контекст кончается: ОБЯЗАТЕЛЬНО напиши конспект в $handoff
    (что сделано, что осталось, какие файлы тронуты, следующий шаг).

Не трогай .env, secrets/, credentials.*. Не запускай миграции на проде. Не делай
git push и git rebase. Один тикет — один сеанс: не берись за соседние тикеты.
EOF
}

run_ticket() {
  local issue="$1" id result handoff attempt=1 mode=fresh status
  id="$(issue_id "$issue")"
  result="$W/results/$id.json"
  handoff="$W/handoff/$id.md"

  while [ "$attempt" -le "$RETRIES" ]; do
    log "[$id] attempt $attempt/$RETRIES (mode=$mode)"
    local prompt; prompt="$(build_prompt "$issue" "$id" "$handoff" "$mode")"
    if [ "$DRY" = 1 ]; then printf '%s\n' "$prompt"; return 0; fi
    claude -p --output-format text --model opus --max-budget-usd "$BUDGET" \
      "${PERM_FLAGS[@]}" "$prompt" > "$W/logs/$id.attempt$attempt.log" 2>&1
    local rc=$?
    if [ -f "$result" ]; then
      status="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("status",""))' "$result" 2>/dev/null)"
      log "[$id] status=$status rc=$rc"
      case "$status" in
        PASS)                 move_ticket "$issue" in-review; break ;;
        BLOCKED|NEEDS_HUMAN)  break ;;
        CONTINUE)             rm -f "$result"; mode=resume ;;
        *)                    mode=resume ;;
      esac
    else
      log "[$id] session ended without a verdict (rc=$rc) — resuming"
      mode=resume
    fi
    attempt=$((attempt + 1))
  done

  [ -f "$result" ] || printf '{"id":"%s","status":"NEEDS_HUMAN","blockers":"no verdict after %s attempts"}\n' \
    "$id" "$RETRIES" > "$result"
  printf '%s\t%s\t%s\n' "$id" \
    "$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("status",""))' "$result" 2>/dev/null)" \
    "$(date '+%F %T')" >> "$W/summary.tsv"
}

status_cmd() {
  echo "== results"
  for f in "$W"/results/*.json; do
    [ -f "$f" ] || { echo "  (пусто)"; break; }
    python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));print(f"  {d.get(\"id\",\"?\"):<40} {d.get(\"status\",\"?\"):<12} {d.get(\"commit\",\"\")[:9]} {d.get(\"summary\",\"\")[:60]}")' "$f"
  done
  echo "== lifecycle"
  for d in backlog in-work in-review done; do
    printf '  %-10s %s\n' "$d" "$(find "$ISSUES_ROOT/$d" -name '*.md' 2>/dev/null | wc -l | tr -d ' ')"
  done
}

case "$CMD" in
  collect) collect ;;
  status)  status_cmd ;;
  run)
    collect
    [ -s "$LIST" ] || { log "nothing to do"; exit 0; }
    git rev-parse HEAD > "$START_REF_FILE"
    log "== night run start, $(wc -l < "$LIST" | tr -d ' ') tickets, one session at a time"
    while IFS= read -r issue; do
      # backlog → in-work before the session starts, so a crash leaves the ticket
      # visibly in progress rather than silently back in the queue. A dry run
      # only prints the prompt, so it must leave the lifecycle untouched.
      rel="${issue#"$ROOT"/}"
      if [ "$DRY" != 1 ] && case "$rel" in */backlog/*) true ;; *) false ;; esac; then
        dest="$(printf '%s' "$rel" | sed 's|/backlog/|/in-work/|')"
        mkdir -p "$(dirname "$dest")" && mv "$issue" "$dest" && issue="$ROOT/$dest"
      fi
      run_ticket "$issue"
    done < "$LIST"
    log "== night run done"
    status_cmd
    ;;
  *) sed -n '7,30p' "$0"; exit 1 ;;
esac
