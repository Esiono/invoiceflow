#!/usr/bin/env bash
# Store the QuickBooks (Intuit) app's Client ID and Client Secret in SSM Parameter Store as
# SecureStrings, the same way as the Anthropic key. Input is hidden, so the values never land
# in a file, in shell history, or in a chat.
# Where to find them: developer.intuit.com -> My Hub -> App dashboard -> InvoiceFlow ->
#   Keys and credentials (Development) -> Show credentials.
# Usage: bash scripts/store_qbo_keys.sh
set -euo pipefail

PREFIX=/invoiceflow/dev/qbo

read -rsp "Paste the Client ID (input is hidden), then press Enter: " CLIENT_ID
echo
read -rsp "Paste the Client Secret (input is hidden), then press Enter: " CLIENT_SECRET
echo
if [[ ${#CLIENT_ID} -lt 20 || ${#CLIENT_SECRET} -lt 20 ]]; then
  echo "One of the values looks too short. Nothing stored."
  exit 1
fi
if [[ "$CLIENT_ID" == "$CLIENT_SECRET" ]]; then
  echo "Client ID and Client Secret are the same: one was pasted twice. Nothing stored."
  exit 1
fi

aws ssm put-parameter --name "$PREFIX/client-id" --type SecureString --value "$CLIENT_ID" --overwrite >/dev/null
aws ssm put-parameter --name "$PREFIX/client-secret" --type SecureString --value "$CLIENT_SECRET" --overwrite >/dev/null
unset CLIENT_ID CLIENT_SECRET

echo "Stored. Metadata only (the values are not printed):"
aws ssm describe-parameters \
  --parameter-filters "Key=Name,Option=BeginsWith,Values=$PREFIX/" \
  --query 'Parameters[].{Name:Name,Type:Type,Version:Version}' --output table
