#!/usr/bin/env bash
# Create the budget alerts and the Terraform state bucket (infra/bootstrap),
# then commit the provider lock file so CI and your PC use the same AWS provider version.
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
# Shows the plan first. Expect "8 to add". Type yes to create.
terraform apply

cd "$REPO_ROOT"
git add infra/bootstrap/.terraform.lock.hcl
if git diff --cached --quiet; then
  echo "Lock file already committed."
else
  git commit -m "chore(infra): pin AWS provider with lock file"
  git push
fi
