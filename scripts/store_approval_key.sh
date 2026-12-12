#!/usr/bin/env bash
# Create the HMAC key that signs approval links (ADR-0013) and store it in SSM as a
# SecureString. Generated here, never printed, never in Terraform state.
# Running it again replaces the key: links already emailed stop working.
# Usage: bash scripts/store_approval_key.sh
set -euo pipefail

PARAM=/invoiceflow/dev/approval-hmac-key
KEY=$(python3 -c "import secrets; print(secrets.token_hex(32))")  # 256 random bits
aws ssm put-parameter --name "$PARAM" --type SecureString --value "$KEY" --overwrite >/dev/null
unset KEY
echo "Stored $PARAM (value not printed)."
