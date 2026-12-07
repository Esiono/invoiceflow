#!/usr/bin/env bash
# Log the AWS CLI in to the invoiceflow project from WSL, then verify.
# Usage: bash scripts/aws_login.sh
set -euo pipefail

PROFILE=invoiceflow
REGION=us-east-2
CHROME='/mnt/c/Program Files/Google/Chrome/Application/chrome.exe'

# 1) WSL cannot open a Windows browser by itself. BROWSER tells the AWS CLI to use Chrome.
if [ -x "$CHROME" ]; then
  export BROWSER="$CHROME"
  grep -q "export BROWSER=" ~/.bashrc || echo "export BROWSER='$CHROME'" >> ~/.bashrc
else
  echo "Chrome not found at $CHROME; the CLI will print a URL to open manually."
fi

# 2) Default profile and region for every new terminal (added once).
grep -q "AWS_PROFILE=$PROFILE" ~/.bashrc \
  || echo "export AWS_PROFILE=$PROFILE AWS_REGION=$REGION" >> ~/.bashrc
aws configure set region "$REGION" --profile "$PROFILE"

# 3) Browser sign-in: Chrome opens; click "Sign in" on the invoiceflow card within 1-2 minutes.
aws login --profile "$PROFILE"

# 4) Verify: expect Account <your project account ID>.
aws sts get-caller-identity --profile "$PROFILE"
echo "Region: $(aws configure get region --profile "$PROFILE")"
