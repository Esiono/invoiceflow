# Setup guide

Steps in the order they depend on each other. Each command comes from the header of the script it
runs; read that header for the details. The tests and the free evals need no cloud account (see
[Run it](../README.md#run-it)); everything below does.

You need: an AWS account, Terraform (>= 1.11), the AWS CLI, uv, an Anthropic API key, and a QuickBooks sandbox app from developer.intuit.com.

Tip: `bash scripts/run.sh <command...>` runs any command below, keeps the full output in
`logs/last.log` and prints only a short summary.

## 1. Install and test locally
```bash
uv sync && uv run pytest -q
```

## 2. Log in to AWS
```bash
bash scripts/aws_login.sh
```
Written for WSL: it sets the `invoiceflow` profile and region `us-east-2`, then opens a browser sign-in.

## 3. Create the budget alerts and the Terraform state bucket
```bash
bash scripts/bootstrap_infra.sh
```
Asks for an email for budget alerts, shows the plan (expect "7 to add") and asks for `yes`.

## 4. Store the secrets in SSM
`llm_provider = "bedrock"` changes only the Extract Lambda. The Propose Lambda always calls the
Claude API, so the Anthropic key is needed either way.

Each script reads its values with hidden input (nothing lands in a file or in shell history).
```bash
bash scripts/store_api_key.sh        # Anthropic API key (the default llm_provider)
bash scripts/store_approval_key.sh   # HMAC key that signs approval links; generated, never printed
bash scripts/store_qbo_keys.sh       # QuickBooks Client ID and Client Secret (Intuit app dashboard)
bash scripts/store_qbo_token.sh      # QuickBooks refresh token (from Intuit's OAuth 2.0 Playground)
```
If you set `llm_provider = "bedrock"`, also run this once to accept the model
agreements and smoke-test both models (an agreement can take up to 15 minutes to become available):
```bash
bash scripts/bedrock_enable_models.sh
```

## 5. Prepare the QuickBooks sandbox (once)
First turn on multicurrency in the sandbox company (Settings → Account and settings → Advanced →
Currency). QuickBooks does not let you turn it off again.

Every `qbo_*` script needs your sandbox company ID and exits with "Set QBO_REALM_ID to your sandbox
company ID" without it. Export it first, in the same terminal:
```bash
export QBO_REALM_ID=<your sandbox company ID>
```
The setup scripts are safe to run twice.
```bash
uv run python scripts/qbo_setup_mxn.py        # adds MXN, two Mexican vendors, importer expense accounts
uv run python scripts/qbo_setup_accounts.py   # creates "IVA Acreditable" and "Sales Tax Paid"
uv run python scripts/qbo_smoke.py            # read-only check that the sandbox is reachable
uv run python scripts/qbo_accounts.py         # optional: list the expense accounts the agent can pick
```

## 6. Configure and deploy the dev stack
Copy `infra/envs/dev/terraform.tfvars.example` to `infra/envs/dev/terraform.tfvars` (git-ignored) and
set `approver_email` and `qbo_realm_id` (the same company ID as `QBO_REALM_ID`; it has no default). Then:
```bash
bash scripts/deploy_dev.sh
```
It builds the Lambda package, runs `terraform init`, shows the plan and asks for `yes`. After the first
apply, AWS sends **two** emails to the approver address; click the link in both:
- the SES address verification: without it, sending the approval email fails;
- the SNS alerts subscription confirmation: without it, no alert is delivered.
`bash scripts/deploy_dev.sh destroy` removes the dev pipeline (the state bucket stays).

## 7. Try it
```bash
uv run python scripts/try_pipeline.py             # Mexican XML, US PDF, the same PDF again (duplicate)
uv run python scripts/try_approval.py             # uploads a CFDI and waits for the approval email
uv run python scripts/try_approval.py --status    # after you click: the result and the audit chain
```
`try_approval.py` needs the vendor "Transportes del Norte" from step 5.
