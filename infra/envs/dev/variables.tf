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
