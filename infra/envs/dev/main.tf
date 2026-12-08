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
}
