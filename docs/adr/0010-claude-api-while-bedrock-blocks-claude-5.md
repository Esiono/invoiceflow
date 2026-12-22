# ADR-0010: The Lambda calls the Claude API while Bedrock blocks Claude 5.x for this account

Status: Accepted (2026-12-07). Changes decision 1 of ADR-0009; Bedrock stays a one-setting switch.

## Context
After deploying M3, Bedrock refused Claude Haiku 5.5 with 403 "not available for this account".
This happened even though:
- the Marketplace agreements for Haiku 5.5 and Sonnet 5.5 were created and showed `AVAILABLE`;
- the account showed `AUTHORIZED`;
- Haiku 4.5 worked on the same account and credentials.

Public reports show the same restriction on Claude 5.x on Bedrock:
- old accounts are affected too;
- the error points to AWS Sales;
- support cases have gone unanswered for weeks.

**Root cause (found 2026-12-07 in the Bedrock console's model page):** the account's Bedrock
quota for Claude Haiku 5.5 is **0 tokens per minute** (the AWS default is 10M). Bedrock answers
every call to a model with a zero quota with "not available for this account". The quota for
Haiku 4.5 is normal (50 requests/min, 5M tokens/min), which is why it works. Only AWS can raise a
quota: a Service Quotas increase request, which AWS may decline for new accounts.

## Options
| Option | Model the eval chose? | Secret in the cloud? | Available now? |
|---|---|---|---|
| 1. Wait for AWS (support/sales case) | Yes | No | No: unknown wait, blocks v0.1 |
| 2. Bedrock with Haiku 4.5 | No: not the eval winner, ~10× Haiku 5.5's price ($1/$5 vs $0.10/$0.50 per MTok) | No | Yes |
| 3. **Claude API from Lambda, key from SSM** | Yes: Haiku 5.5 + Sonnet 5.5 | One, encrypted, read by the role | Yes |

## Decision
Option 3, with Bedrock kept as a switch:
- **`LLM_PROVIDER=anthropic`** (Terraform variable `llm_provider`, default). The Lambda reads
  the key from SSM SecureString `/invoiceflow/dev/anthropic-api-key` once per container. The
  role may read only that parameter, and decrypt only through SSM.
- **The key never appears** in code, Terraform, state, environment values or logs. The Lambda
  gets only the parameter's *name*.
- **`LLM_PROVIDER=bedrock`** switches the Extract Lambda back with no code change. The Bedrock
  IAM grants stay in place. The switch does not reach the posting agent: the Propose Lambda (M6)
  always calls the Claude API, so the key is still needed.
- Same models and fallback as the eval (ADR-0008), so the eval numbers apply as measured. The
  eval itself ran on the Claude API.

## Consequences
- One long-lived secret exists. Mitigations:
  - encrypted at rest (KMS);
  - readable only by this role and admins;
  - spend capped by the Claude Console's limits and the AWS budget;
  - rotation is a one-line script (`scripts/store_api_key.sh`).
- **Quota requests (2026-12-07):** increases for the global Haiku 5.5 (L-F26CA8D1) and Sonnet
  5.5 (L-31AB82D0) quotas. The API only accepts values above the 10M default, so we asked for
  11M. **AWS declined the Haiku 5.5 request the same day**, citing "regional availability,
  account history, and usage patterns": access "is subject to change automatically as time
  passes". So this is an account-history gate for a new account, not something to fix now.
- **To switch back to Bedrock:** when the quota becomes non-zero (check with
  `aws service-quotas get-service-quota --service-code bedrock --quota-code L-F26CA8D1`), set
  `llm_provider = "bedrock"`.
- **Next step to remove the secret:** Claude API Workload Identity Federation (the Lambda's AWS
  identity exchanged for short-lived Claude API credentials), or Bedrock once AWS enables
  Claude 5.x.
- **Outbound internet:** the Lambda isn't in a VPC, so it reaches `api.anthropic.com` directly.
- A Claude API outage is now a dependency. The SDK retries; failures go to `failed` and can be
  re-run.
