# ---- S3 inbox: where invoices are uploaded ---------------------------------------------

resource "aws_s3_bucket" "inbox" {
  bucket        = "${local.name}-inbox-${local.account_id}"
  force_destroy = true # dev only: lets "terraform destroy" remove test uploads
}

resource "aws_s3_bucket_public_access_block" "inbox" {
  bucket                  = aws_s3_bucket.inbox.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "inbox" {
  bucket = aws_s3_bucket.inbox.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Refuse any request that is not over TLS.
data "aws_iam_policy_document" "inbox_tls_only" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.inbox.arn,
      "${aws_s3_bucket.inbox.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "inbox" {
  bucket = aws_s3_bucket.inbox.id
  policy = data.aws_iam_policy_document.inbox_tls_only.json
  # Apply after the public access block, or AWS may reject the policy call.
  depends_on = [aws_s3_bucket_public_access_block.inbox]
}

resource "aws_s3_bucket_lifecycle_configuration" "inbox" {
  bucket = aws_s3_bucket.inbox.id
  rule {
    id     = "expire-dev-uploads"
    status = "Enabled"
    filter {
      prefix = local.inbox_prefix
    }
    expiration {
      days = var.inbox_retention_days
    }
  }
}

# Send "Object Created" events to EventBridge (workflow.tf picks them up).
resource "aws_s3_bucket_notification" "inbox" {
  bucket      = aws_s3_bucket.inbox.id
  eventbridge = true
}

# ---- DynamoDB: one item per uploaded invoice ---------------------------------------------

resource "aws_dynamodb_table" "invoices" {
  name         = "${local.name}-invoices"
  billing_mode = "PAY_PER_REQUEST" # pay per request: costs ~$0 at dev volume
  hash_key     = "invoice_id"

  attribute {
    name = "invoice_id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }
}
