#!/usr/bin/env bash
# Get the demo ready in one command (WSL): AWS login if needed, the four browser tabs, OBS.
# Usage: bash scripts/demo_prep.sh            log in if needed, open the tabs
#        bash scripts/demo_prep.sh --record   ...and start recording in OBS Studio
# Then run: uv run python scripts/try_approval.py
set -euo pipefail

PROFILE=invoiceflow
REGION=us-east-2
REPO="$(cd "$(dirname "$0")/.." && pwd)"
CHROME='/mnt/c/Program Files/Google/Chrome/Application/chrome.exe'
OBS_DIR='C:\Program Files\obs-studio\bin\64bit'

# 1) AWS: reuse the session if it still works, otherwise sign in again.
if ! aws sts get-caller-identity --profile "$PROFILE" >/dev/null 2>&1; then
  bash "$REPO/scripts/aws_login.sh" >/dev/null
fi
echo "AWS session OK ($REGION)"

# 2) The tabs the demo uses, in order, in one new Chrome window.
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

# 3) Optional: start OBS recording (OBS must run from its own folder to find its files).
if [ "${1:-}" = "--record" ]; then
  cmd.exe /c "cd /d \"$OBS_DIR\" && start obs64.exe --startrecording --minimize-to-tray" \
    >/dev/null 2>&1
  echo "OBS is recording. Stop it from the tray icon when the demo ends."
fi

sleep 2
clear
echo "Ready. First command of the demo:"
echo "  uv run python scripts/try_approval.py"
