provider "aws" {
  region = var.region
  default_tags {
    tags = {
      project    = "invoiceflow"
      component  = "app"
      env        = "dev"
      owner      = var.owner
      managed_by = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  name         = "invoiceflow-dev"
  account_id   = data.aws_caller_identity.current.account_id
  inbox_prefix = "inbox/"

  # Built from known values, not read from the Lambda resource: a policy that reads the Lambda
  # is "known after apply" whenever the code changes, so every deploy showed a fake change.
  extract_function_arn = "arn:aws:lambda:${var.region}:${local.account_id}:function:${local.name}-extract"

  # Same reason for the state machine: a policy document that reads aws_sfn_state_machine.pipeline.arn
  # is "known after apply" whenever the state machine changes, so the events and m6 role policies
  # showed a fake change with every workflow edit. The ARN is fixed by the name.
  pipeline_arn = "arn:aws:states:${var.region}:${local.account_id}:stateMachine:${local.name}-pipeline"
}
