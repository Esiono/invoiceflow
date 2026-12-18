# Least privilege: each role can do exactly what its component needs, on its own resources.

# ---- Extract Lambda role -------------------------------------------------------------------

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "extract" {
  name               = "${local.name}-extract"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

locals {
  # Global inference profile ARN for each model (the Lambda calls these IDs).
  inference_profiles = {
    for m in var.bedrock_models :
    m => "arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/global.${m}"
  }
}

data "aws_iam_policy_document" "extract" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.extract.arn}:*"]
  }

  statement {
    sid       = "ReadInbox"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.inbox.arn}/${local.inbox_prefix}*"]
  }

  # Without ListBucket, asking for a missing object returns 403 instead of 404, and the
  # handler could not tell "no XML next to this PDF" from "access denied". No s3:prefix
  # condition: S3 only sets that key on list requests, so it would block the 404 too.
  # The bucket holds nothing but the inbox.
  statement {
    sid       = "ListInbox"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.inbox.arn]
  }

  statement {
    sid       = "InvoicesTable"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.invoices.arn]
  }

  # Claude API path (ADR-0010): read exactly one parameter, the API key. SecureString values
  # are encrypted with the AWS-managed "aws/ssm" KMS key, so decrypting is also needed, but
  # only when the request comes through SSM in this Region.
  statement {
    sid       = "ReadApiKey"
    actions   = ["ssm:GetParameter"]
    resources = ["arn:aws:ssm:${var.region}:${local.account_id}:parameter${var.api_key_param}"]
  }

  statement {
    sid       = "DecryptApiKeyViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"] # the aws/ssm key ID differs per account; the condition limits its use
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  # Bedrock global cross-Region inference needs three grants per model (AWS docs,
  # "Global cross-Region inference", IAM policy requirements):
  # 1. the inference profile in our Region,
  # 2. the model in our Region, only when called through that profile,
  # 3. the model with no Region ("unspecified"), because AWS picks the Region at run time.
  statement {
    sid       = "InvokeThroughGlobalProfiles"
    actions   = ["bedrock:InvokeModel"]
    resources = values(local.inference_profiles)
  }

  dynamic "statement" {
    for_each = local.inference_profiles
    content {
      sid       = "RegionalModel${replace(title(replace(statement.key, "/[.-]/", " ")), " ", "")}"
      actions   = ["bedrock:InvokeModel"]
      resources = ["arn:aws:bedrock:${var.region}::foundation-model/${statement.key}"]
      condition {
        test     = "StringEquals"
        variable = "aws:RequestedRegion"
        values   = [var.region]
      }
      condition {
        test     = "StringEquals"
        variable = "bedrock:InferenceProfileArn"
        values   = [statement.value]
      }
    }
  }

  dynamic "statement" {
    for_each = local.inference_profiles
    content {
      sid       = "GlobalModel${replace(title(replace(statement.key, "/[.-]/", " ")), " ", "")}"
      actions   = ["bedrock:InvokeModel"]
      resources = ["arn:aws:bedrock:::foundation-model/${statement.key}"]
      condition {
        test     = "StringEquals"
        variable = "aws:RequestedRegion"
        values   = ["unspecified"]
      }
      condition {
        test     = "StringEquals"
        variable = "bedrock:InferenceProfileArn"
        values   = [statement.value]
      }
    }
  }
}

resource "aws_iam_role_policy" "extract" {
  name   = "extract"
  role   = aws_iam_role.extract.id
  policy = data.aws_iam_policy_document.extract.json
}

# ---- Step Functions role: may only invoke the extract Lambda --------------------------

data "aws_iam_policy_document" "states_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "workflow" {
  name               = "${local.name}-workflow"
  assume_role_policy = data.aws_iam_policy_document.states_assume.json
}

data "aws_iam_policy_document" "workflow" {
  statement {
    actions = ["lambda:InvokeFunction"]
    resources = concat(
      [local.extract_function_arn, "${local.extract_function_arn}:*"],
      [for k in ["propose", "request-approval", "execute"] : local.fn_arn[k]],
      [for k in ["propose", "request-approval", "execute"] : "${local.fn_arn[k]}:*"],
    )
  }
  statement {
    actions   = ["sns:Publish"]
    resources = [local.alerts_topic_arn]
  }
}

resource "aws_iam_role_policy" "workflow" {
  name   = "invoke-steps"
  role   = aws_iam_role.workflow.id
  policy = data.aws_iam_policy_document.workflow.json
}

# ---- EventBridge role: may only start this workflow ----------------------------------

data "aws_iam_policy_document" "events_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "events" {
  name               = "${local.name}-events"
  assume_role_policy = data.aws_iam_policy_document.events_assume.json
}

data "aws_iam_policy_document" "events" {
  statement {
    actions   = ["states:StartExecution"]
    resources = [local.pipeline_arn]
  }
}

resource "aws_iam_role_policy" "events" {
  name   = "start-pipeline"
  role   = aws_iam_role.events.id
  policy = data.aws_iam_policy_document.events.json
}
