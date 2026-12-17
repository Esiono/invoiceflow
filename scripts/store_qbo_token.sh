#!/usr/bin/env bash
# Store the QuickBooks refresh token from Intuit's OAuth 2.0 Playground in SSM (SecureString).
# The refresh token lets our code get a new 1-hour access token without a person logging in.
# Intuit may return a new refresh token on each refresh; the code (QboAuth, used by the Lambdas and
# scripts/qbo_smoke.py) saves it back to SSM, so you store it by hand only to start or recover.
# Usage: bash scripts/store_qbo_token.sh
set -euo pipefail

PARAM=/invoiceflow/dev/qbo/refresh-token

read -rsp "Paste the Refresh Token (input is hidden), then press Enter: " TOKEN
echo
if [[ ${#TOKEN} -lt 20 || "$TOKEN" == *" "* ]]; then
  echo "That does not look like a refresh token. Nothing stored."
  exit 1
fi

aws ssm put-parameter --name "$PARAM" --type SecureString --value "$TOKEN" --overwrite >/dev/null
unset TOKEN
echo "Stored $PARAM (value not printed)."
