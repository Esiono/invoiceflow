#!/usr/bin/env bash
# Store the Anthropic API key in SSM Parameter Store as a SecureString (see ADR-0002).
# The key is read with hidden input, so it never lands in a file or in shell history.
# Usage: bash scripts/store_api_key.sh
set -euo pipefail

PARAM=/invoiceflow/dev/anthropic-api-key

read -rsp "Paste your Anthropic API key (right-click to paste; input is hidden), then press Enter: " KEY
echo
if [[ "$KEY" != sk-ant-* ]]; then
  echo "That does not look like an Anthropic API key (it should start with sk-ant-). Nothing stored."
  exit 1
fi

aws ssm put-parameter --name "$PARAM" --type SecureString --value "$KEY" --overwrite >/dev/null
unset KEY

echo "Stored. Metadata only (the key itself is not printed):"
aws ssm describe-parameters \
  --parameter-filters "Key=Name,Values=$PARAM" \
  --query 'Parameters[0].{Name:Name,Type:Type,Version:Version}'
