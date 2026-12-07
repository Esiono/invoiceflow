# ADR-0006: Call Claude on Bedrock through bedrock-runtime, not bedrock-mantle

Status: Accepted (2026-12-07). Supersedes the endpoint part of ADR-0001 (region us-east-2 stays).

## Context
In account 155312144691 (us-east-2), every call to the bedrock-mantle endpoint returned
403 "anthropic.claude-haiku-4-5 is not available for this account", including in the console playground.

What we found, step by step:
1. `get-foundation-model-availability` showed `authorizationStatus: AUTHORIZED` but
   `agreementAvailability: NOT_AVAILABLE`: the AWS Marketplace agreement for the model was missing.
2. We created it with `list-foundation-model-agreement-offers` + `create-foundation-model-agreement`.
   After about 15 minutes the agreement showed `AVAILABLE`.
3. bedrock-mantle still returned 403.
4. The same account and credentials called `bedrock-runtime converse` with
   `us.anthropic.claude-haiku-4-5-20251001-v1:0` successfully. Quotas were non-zero (50 requests/min).

So the account can use Claude, but the mantle endpoint does not accept it yet.

## Options
1. Wait for mantle and open an AWS support case.
2. Switch the Bedrock path to bedrock-runtime (InvokeModel) with `anthropic.AnthropicBedrock`.
3. Use only the Claude API.

## Decision
Option 2. `AnthropicBedrock` accepts the same `messages.create(...)` arguments as the Claude API client,
so `complete()` and everything above it stay unchanged. Only `make_client()` and the Bedrock model IDs changed.

Model IDs are global cross-Region inference profiles (`global.anthropic...`). Global profiles route to any
AWS Region with capacity. We do not need US-only data residency for test invoices.

## Consequences
- Bedrock works today, with no support case.
- Haiku 4.5 on bedrock-runtime needs an inference profile ID; its bare model ID is not served on demand.
- 5.5 models may need their own Marketplace agreement (same two CLI commands, per model).
- If mantle starts working later, switching back is a two-line change in `client.py`.
