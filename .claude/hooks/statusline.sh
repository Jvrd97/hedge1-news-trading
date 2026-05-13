#!/usr/bin/env bash
# statusline.sh
# Reads JSON from stdin, prints status line.
# Schema: https://docs.claude.com/en/docs/claude-code/statusline

set -uo pipefail

INPUT=$(cat)

if ! command -v jq >/dev/null 2>&1; then
  BRANCH=$(git branch --show-current 2>/dev/null || echo "?")
  echo "[$BRANCH] (install jq for full statusline)"
  exit 0
fi

# Extract fields per actual Claude Code schema
MODEL=$(echo "$INPUT" | jq -r '.model.display_name // "?"')
PCT=$(echo "$INPUT" | jq -r '.context_window.used_percentage // 0' | cut -d. -f1)
LIMIT=$(echo "$INPUT" | jq -r '.context_window.context_window_size // 200000')
COST=$(echo "$INPUT" | jq -r '.cost.total_cost_usd // 0')
RATE_PCT=$(echo "$INPUT" | jq -r '.rate_limits.five_hour.used_percentage // 0' | cut -d. -f1)

# Git branch
BRANCH=$(git branch --show-current 2>/dev/null || echo "?")

# Format limit (k/m suffix)
if [[ "$LIMIT" -ge 1000000 ]]; then
  LIMIT_FMT="$(( LIMIT / 1000000 ))M"
else
  LIMIT_FMT="$(( LIMIT / 1000 ))k"
fi

# Format cost
COST_FMT=$(printf '%.2f' "$COST" 2>/dev/null || echo "0.00")

# Smart Zone indicator (based on % used)
if [[ "$PCT" -lt 50 ]]; then
  ZONE="✅ SMART"
elif [[ "$PCT" -lt 75 ]]; then
  ZONE="⚠️  TRANSIT"
else
  ZONE="🔴 DUMB - /clear"
fi

# Rate limit warning
RATE_WARN=""
if [[ "$RATE_PCT" -ge 80 ]]; then
  RATE_WARN=" | 🚨 rate ${RATE_PCT}%"
elif [[ "$RATE_PCT" -ge 60 ]]; then
  RATE_WARN=" | ⚡ rate ${RATE_PCT}%"
fi

echo "[$BRANCH] $MODEL | ctx ${PCT}%/${LIMIT_FMT} $ZONE | \$${COST_FMT}${RATE_WARN}"