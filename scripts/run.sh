#!/usr/bin/env bash
# Run a command, keep the full output in a log, print only what matters.
#   bash scripts/run.sh <command...>
#   e.g. bash scripts/run.sh bash scripts/deploy_dev.sh
#        bash scripts/run.sh uv run python scripts/try_approval.py --status
# Full output: logs/last.log (git-ignored). The summary is what to paste in the chat.
# Interactive prompts (like Terraform's "yes") still work: input goes to the command.
set -uo pipefail

if [[ $# -eq 0 ]]; then
  echo "usage: bash scripts/run.sh <command...>"
  exit 2
fi
REPO="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$REPO/logs"
LOG="$REPO/logs/run-$(date +%Y%m%d-%H%M%S).log"
START=$(date +%s)

"$@" 2>&1 | tee "$LOG"
CODE=${PIPESTATUS[0]}
cp "$LOG" "$REPO/logs/last.log"

# Lines worth reading: results, statuses, counts, errors (no secrets are printed by our
# scripts; AWS and Terraform output is already redacted of credentials).
KEEP='Apply complete|Plan: |No changes|Error|ERROR|error:|Exception|Traceback|FAILED|failed|passed|status=|bill_id|"status"|issues=|prompt=|audit:|Stored |Created:|Added:|Exists:|Uploaded |Check your email|\| \*\*|fully correct|unsafe|Spent|cost per|Miss '
echo
echo "================ SUMMARY (paste this) ================"
echo "command: $*"
echo "exit code: $CODE   time: $(( $(date +%s) - START ))s   full log: logs/$(basename "$LOG")"
echo "------------------------------------------------------"
grep -E "$KEEP" "$LOG" | grep -vE "Refreshing state|Reading\.\.\.|Read complete" | cut -c1-300 | tail -n 25
if [[ $CODE -ne 0 ]]; then
  echo "------------------------ last lines ------------------------"
  tail -n 15 "$LOG" | cut -c1-300
fi
echo "======================================================"
exit "$CODE"
