terraform {
  required_version = ">= 1.11.0, < 2.0.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0" # exact version pinned in .terraform.lock.hcl (commit it)
    }
  }

  # Remote state in the bucket created by infra/bootstrap, with S3 native locking.
  # The bucket name includes the account ID, so scripts/deploy_dev.sh passes it with
  # -backend-config="bucket=..." instead of hard-coding it here.
  backend "s3" {
    key          = "dev/app.tfstate"
    region       = "us-east-2"
    encrypt      = true
    use_lockfile = true
  }
}
