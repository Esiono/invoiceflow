#!/usr/bin/env bash
# Get the demo ready in one command (WSL): AWS login if needed, the preflight checks, and the
# four browser tabs open
# so you can check you are signed in to GitHub, Gmail, AWS and the QuickBooks sandbox.
# Usage: bash scripts/demo_prep.sh
# Then start your screen recorder and run: uv run python scripts/demo_run.py
set -euo pipefail

PROFILE=invoiceflow
REGION=us-east-2
REPO="$(cd "$(dirname "$0")/.." && pwd)"
CHROME='/mnt/c/Program Files/Google/Chrome/Application/chrome.exe'

# 1) AWS: reuse the session if it still works, otherwise sign in again.
if ! aws sts get-caller-identity --profile "$PROFILE" >/dev/null 2>&1; then
  bash "$REPO/scripts/aws_login.sh" >/dev/null
fi
echo "AWS session OK ($REGION)"

# 2) Everything the demo depends on (repo, tests, AWS, alerts, QuickBooks). Stop on a failure.
bash "$REPO/scripts/demo_preflight.sh" || exit 1
sleep 5  # time to read the results before the tabs open

# 3) The tabs the demo uses, in order, in one new Chrome window.
sm_arn="$(terraform -chdir="$REPO/infra/envs/dev" output -raw state_machine_arn)"
urls=(
  "https://github.com/Esiono/invoiceflow"
  "https://mail.google.com/mail/u/0/#search/%22Approve+bill%22"
  "https://$REGION.console.aws.amazon.com/states/home?region=$REGION#/statemachines/view/$sm_arn"
  "https://sandbox.qbo.intuit.com/app/vendors"
)
if [ -x "$CHROME" ]; then
  "$CHROME" --new-window "${urls[@]}" >/dev/null 2>&1 &
  echo "Opened ${#urls[@]} tabs: README, Gmail, Step Functions, QuickBooks vendors"
else
  printf 'Chrome not found; open these:\n'; printf '  %s\n' "${urls[@]}"
fi

sleep 2
clear
echo "Ready. Check each tab is signed in, start recording, then run:"
echo "  uv run python scripts/demo_run.py"
