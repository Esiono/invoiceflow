#!/usr/bin/env bash
# Create the budget alerts and the Terraform state bucket (infra/bootstrap),
# and tell you if the provider lock file changed. It never commits or pushes: main is protected,
# so a changed lock file goes in through a pull request.
# Usage: bash scripts/bootstrap_infra.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT/infra/bootstrap"

# terraform.tfvars is git-ignored: your email stays on your PC.
# A copy of the example file still has the placeholder email: start over in that case.
if [ -f terraform.tfvars ] && grep -q "you@example.com" terraform.tfvars; then
  echo "terraform.tfvars still has the example email; asking again."
  rm terraform.tfvars
fi
if [ ! -f terraform.tfvars ]; then
  read -rp "Email for budget alerts: " EMAIL
  printf 'alert_email        = "%s"\nmonthly_budget_usd = "25"\n' "$EMAIL" > terraform.tfvars
fi

terraform init -input=false
# Shows the plan first. Expect "7 to add". Type yes to create.
terraform apply

cd "$REPO_ROOT"
# main is protected (changes only through pull requests), so never push from here.
if [ -n "$(git status --porcelain -- infra/bootstrap/.terraform.lock.hcl)" ]; then
  echo "Provider versions changed (infra/bootstrap/.terraform.lock.hcl): commit it in a pull request."
fi
