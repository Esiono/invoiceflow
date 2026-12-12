#!/usr/bin/env bash
# Build the Lambda package and deploy the dev pipeline (infra/envs/dev).
# Usage:
#   bash scripts/deploy_dev.sh           # build + plan + apply (type "yes" to confirm)
#   bash scripts/deploy_dev.sh destroy   # remove the dev pipeline (the state bucket stays)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REGION="us-east-2"
cd "$REPO_ROOT"

# Fails here, with a clear message, if the AWS login expired.
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)" || {
  echo "Not logged in to AWS. Run: bash scripts/aws_login.sh"
  exit 1
}
STATE_BUCKET="invoiceflow-tfstate-${ACCOUNT}-${REGION}"

cd infra/envs/dev
terraform init -input=false -backend-config="bucket=${STATE_BUCKET}"

if [ "${1:-}" = "destroy" ]; then
  terraform destroy
  exit 0
fi

bash "$REPO_ROOT/scripts/build_lambda.sh"
# Shows the plan first. The first deploy creates 18 resources. Type yes to apply.
terraform apply  # prints the outputs (bucket, table, state machine, function) at the end

cd "$REPO_ROOT"
# main is protected (changes only through pull requests), so never push from here.
if ! git diff --quiet -- infra/envs/dev/.terraform.lock.hcl; then
  echo "Provider versions changed (infra/envs/dev/.terraform.lock.hcl): commit it in a pull request."
fi
