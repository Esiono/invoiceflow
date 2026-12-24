#!/usr/bin/env bash
# Check everything the demo depends on, read-only, and print PASS/FAIL per item.
# Needs QBO_REALM_ID (your sandbox company ID) exported.
# Usage: bash scripts/demo_preflight.sh    (exit 1 if any check fails)
set -uo pipefail

PROFILE=invoiceflow
REGION=us-east-2
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO" || exit 1
export AWS_PROFILE=$PROFILE AWS_REGION=$REGION
fails=0

check() {  # check "<label>" <command...>: run quietly, print PASS/FAIL and the last output line
  local label=$1; shift
  local out
  if out="$("$@" 2>&1)"; then
    printf '\033[32mPASS\033[0m  %-34s %s\n' "$label" "$(tail -n1 <<<"$out")"
  else
    printf '\033[31mFAIL\033[0m  %-34s %s\n' "$label" "$(tail -n1 <<<"$out")"
    fails=$((fails + 1))
  fi
}

tf() { terraform -chdir="$REPO/infra/envs/dev" output -raw "$1"; }

git_clean() { local branch behind
  git fetch -q origin && [ -z "$(git status --porcelain --untracked-files=no)" ] \
    || { echo "local edits, or fetch failed"; return 1; }
  branch="$(git branch --show-current)"
  behind="$(git rev-list --count "HEAD..origin/$branch")" || return 1
  [ "$behind" -eq 0 ] || { echo "$branch is $behind commit(s) behind origin: pull first"; return 1; }
  echo "$branch @ $(git rev-parse --short HEAD), no local edits"; }
tests() { uv run pytest -q 2>&1 | tail -n1 | grep -E '^[0-9]+ passed'; }
aws_login() { aws sts get-caller-identity --query Account --output text >/dev/null && echo "signed in"; }
state_machine() { aws stepfunctions describe-state-machine --state-machine-arn "$(tf state_machine_arn)" \
  --query status --output text | grep -x ACTIVE; }
last_runs() { local s; s="$(aws stepfunctions list-executions --state-machine-arn "$(tf state_machine_arn)" \
  --max-results 5 --query 'executions[].status' --output text | tr '\t' ' ')" || return 1
  [ -z "$s" ] && { echo "no runs yet"; return 0; }
  grep -q RUNNING <<<"$s" && { echo "a run is still RUNNING (waiting for approval?)"; return 1; }
  echo "$s"; }
alerts() { local arn; arn="$(aws sns list-topics --query "Topics[?ends_with(TopicArn,':invoiceflow-dev-alerts')].TopicArn" --output text)"
  aws sns list-subscriptions-by-topic --topic-arn "$arn" --query 'Subscriptions[].SubscriptionArn' \
    --output text | grep -qv PendingConfirmation && echo "email subscription confirmed"; }
quickbooks() { local out  # qbo_smoke.py exits 0 even when a tax account is missing
  out="$(uv run python scripts/qbo_smoke.py)" || return 1
  ! grep '^Tax account .*: missing' <<<"$out" || return 1
  echo "$out"; }
vendor() { uv run python - <<'PY'
import boto3
from invoiceflow.agent.qbo import QboAuth, QuickBooksBooks
import os
realm = os.environ.get("QBO_REALM_ID", "").strip()
if not realm:
    raise SystemExit("Set QBO_REALM_ID to your sandbox company ID")
b = QuickBooksBooks(auth=QboAuth(ssm=boto3.client("ssm", region_name="us-east-2")), realm_id=realm)
names = {v.name for v in b.search_vendors("Transportes del Norte")}
assert "Transportes del Norte" in names, "vendor missing: run scripts/qbo_setup_mxn.py"
print("Transportes del Norte exists")
PY
}

echo "Demo preflight ($(date '+%Y-%m-%d %H:%M'))"
check "Repo clean and fetched" git_clean
check "Tests" tests
check "AWS login" aws_login
check "State machine ACTIVE" state_machine
check "No run stuck RUNNING (last 5)" last_runs
check "Alerts subscription" alerts
check "QuickBooks sandbox reachable" quickbooks
check "Demo vendor in QuickBooks" vendor
echo
if [ "$fails" -eq 0 ]; then echo "All checks passed."; else echo "$fails check(s) failed."; exit 1; fi
