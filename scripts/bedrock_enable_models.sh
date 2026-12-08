#!/usr/bin/env bash
# One-time per model: accept the AWS Marketplace offer for the Claude models the pipeline uses,
# then call each one once through Bedrock. Without the agreement, Bedrock returns
# 403 "not available for this account" (ADR-0006).
# Usage: bash scripts/bedrock_enable_models.sh
set -euo pipefail
cd "$(dirname "$0")/.."

for MODEL in anthropic.claude-haiku-5-5 anthropic.claude-sonnet-5-5; do
  STATUS="$(aws bedrock get-foundation-model-availability --model-id "$MODEL" \
    --query agreementAvailability.status --output text)"
  if [ "$STATUS" = "AVAILABLE" ]; then
    echo "$MODEL: agreement already active"
    continue
  fi
  TOKEN="$(aws bedrock list-foundation-model-agreement-offers --model-id "$MODEL" \
    --query "offers[0].offerToken" --output text)"
  aws bedrock create-foundation-model-agreement --model-id "$MODEL" --offer-token "$TOKEN" >/dev/null
  echo "$MODEL: agreement created (can take up to 15 minutes to become AVAILABLE)"
done

echo
echo "Smoke test (one tiny call each):"
uv run python scripts/smoke_llm.py --provider bedrock --tier haiku
uv run python scripts/smoke_llm.py --provider bedrock --tier sonnet
