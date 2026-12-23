variable "region" {
  type    = string
  default = "us-east-2" # ADR-0001
}

variable "owner" {
  type    = string
  default = "eduardo"
}

variable "lambda_zip" {
  description = "Package built by scripts/build_lambda.sh"
  type        = string
  default     = "../../../build/extract.zip"
}

variable "bedrock_models" {
  description = <<-EOT
    Bedrock models the extract Lambda may call, as foundation-model names. They must match the
    default and fallback tiers in src/invoiceflow/llm/client.py (a test checks this), called
    through their global inference profiles (ADR-0006, ADR-0008).
  EOT
  type        = list(string)
  default     = ["anthropic.claude-haiku-5-5", "anthropic.claude-sonnet-5-5"]
}

variable "inbox_retention_days" {
  description = "Uploaded files are deleted after this many days (dev data only)"
  type        = number
  default     = 30
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "llm_provider" {
  description = <<-EOT
    Where the Lambda calls Claude: "anthropic" (Claude API, key from SSM) or "bedrock" (IAM role,
    no key). Claude API by default while AWS does not offer Claude 5.x on Bedrock to this
    account (ADR-0010). Only the Extract Lambda reads this: Propose always uses the Claude API.
  EOT
  type        = string
  default     = "anthropic"
  validation {
    condition     = contains(["anthropic", "bedrock"], var.llm_provider)
    error_message = "llm_provider must be \"anthropic\" or \"bedrock\"."
  }
}

variable "api_key_param" {
  description = "SSM SecureString holding the Claude API key (created by scripts/store_api_key.sh, never by Terraform)"
  type        = string
  default     = "/invoiceflow/dev/anthropic-api-key"
}

variable "approver_email" {
  description = "Who receives approval emails (SES verifies it). Set in git-ignored terraform.tfvars."
  type        = string
}

variable "qbo_realm_id" {
  description = "QuickBooks sandbox company ID (not secret). Set it in git-ignored terraform.tfvars."
  type        = string
}

variable "approval_key_param" {
  description = "SSM SecureString holding the HMAC key for approval links (created by scripts/store_approval_key.sh)."
  type        = string
  default     = "/invoiceflow/dev/approval-hmac-key"
}
