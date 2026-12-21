# ---- M6: propose -> approve by email -> write once (ADR-0013) ------------------------------

# SES sandbox: mail goes only to verified addresses. Creating this identity made AWS send a
# verification email; the approver clicked its link once.
resource "aws_sesv2_email_identity" "approver" {
  email_identity = var.approver_email
}

# ---- Tables ----------------------------------------------------------------------------

# One item per emailed approval. The task token lives here, never in the email.
resource "aws_dynamodb_table" "approvals" {
  name         = "${local.name}-approvals"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "approval_id"

  attribute {
    name = "approval_id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  server_side_encryption {
    enabled = true
  }
}

# Hash-chained audit log: one item per event, keyed by (invoice_id, seq).
resource "aws_dynamodb_table" "audit" {
  name         = "${local.name}-audit"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "invoice_id"
  range_key    = "seq"

  attribute {
    name = "invoice_id"
    type = "S"
  }

  attribute {
    name = "seq"
    type = "N"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

# Tax ID -> vendor ID, learned from approvals.
resource "aws_dynamodb_table" "vendor_map" {
  name         = "${local.name}-vendor-map"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "tax_id"

  attribute {
    name = "tax_id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }
}

# ---- Lambdas (same package as extract, one handler each) --------------------------------

locals {
  m6_functions = {
    propose = {
      handler = "invoiceflow.handlers.approval_flow.propose_handler"
      timeout = 120 # agent turns plus QuickBooks reads
    }
    request-approval = {
      handler = "invoiceflow.handlers.approval_flow.request_approval_handler"
      timeout = 30
    }
    execute = {
      handler = "invoiceflow.handlers.approval_flow.execute_handler"
      timeout = 60
    }
  }

  m6_all = toset(["propose", "request-approval", "approval-web", "execute"])

  m6_env = {
    TABLE_NAME         = aws_dynamodb_table.invoices.name
    APPROVALS_TABLE    = aws_dynamodb_table.approvals.name
    AUDIT_TABLE        = aws_dynamodb_table.audit.name
    VENDOR_MAP_TABLE   = aws_dynamodb_table.vendor_map.name
    QBO_REALM_ID       = var.qbo_realm_id
    APPROVAL_KEY_PARAM = var.approval_key_param
    APPROVER_EMAIL     = var.approver_email
  }

  # ARNs built from names (not read from the resources), as for extract: no fake diffs.
  fn_arn = {
    for k in local.m6_all :
    k => "arn:aws:lambda:${var.region}:${local.account_id}:function:${local.name}-${k}"
  }
}

resource "aws_cloudwatch_log_group" "m6" {
  for_each          = local.m6_all
  name              = "/aws/lambda/${local.name}-${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role" "m6" {
  for_each           = local.m6_all
  name               = "${local.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_lambda_function" "m6" {
  for_each         = local.m6_functions
  function_name    = "${local.name}-${each.key}"
  role             = aws_iam_role.m6[each.key].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = each.value.handler
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  memory_size      = 512
  timeout          = each.value.timeout

  environment {
    variables = merge(
      local.m6_env,
      # The page URL only matters to the step that writes the email.
      each.key == "request-approval" ? { APPROVAL_URL = aws_lambda_function_url.approval.function_url } : {},
      each.key == "propose" ? { ANTHROPIC_API_KEY_PARAM = var.api_key_param } : {}
    )
  }

  depends_on = [aws_cloudwatch_log_group.m6]
}

# ---- The approval page: a public URL; every request is checked by its HMAC signature ------
# Its own resource (not in the for_each above): request-approval needs this URL, and a single
# for_each resource that both makes and uses it would be a dependency cycle.

resource "aws_lambda_function" "approval_web" {
  function_name    = "${local.name}-approval-web"
  role             = aws_iam_role.m6["approval-web"].arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "invoiceflow.handlers.approval_flow.approval_web_handler"
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  memory_size      = 256
  timeout          = 15

  environment {
    variables = local.m6_env
  }

  depends_on = [aws_cloudwatch_log_group.m6]
}

resource "aws_lambda_function_url" "approval" {
  function_name      = aws_lambda_function.approval_web.function_name
  authorization_type = "NONE"
}

# Since October 2025 a public function URL needs both permissions. The second is limited to
# calls that come through the URL, so the function can't be invoked any other way.
resource "aws_lambda_permission" "approval_url" {
  statement_id           = "PublicFunctionUrl"
  action                 = "lambda:InvokeFunctionUrl"
  function_name          = aws_lambda_function.approval_web.function_name
  principal              = "*"
  function_url_auth_type = "NONE"
}

resource "aws_lambda_permission" "approval_invoke" {
  statement_id             = "PublicInvokeViaFunctionUrl"
  action                   = "lambda:InvokeFunction"
  function_name            = aws_lambda_function.approval_web.function_name
  principal                = "*"
  invoked_via_function_url = true
}

# ---- Least-privilege policies, one per function -------------------------------------------

locals {
  ssm_arn   = "arn:aws:ssm:${var.region}:${local.account_id}:parameter"
  qbo_param = "${local.ssm_arn}/invoiceflow/dev/qbo"
}

data "aws_iam_policy_document" "m6" {
  for_each = local.m6_all

  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.m6[each.key].arn}:*"]
  }

  statement {
    sid       = "InvoicesTable"
    actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
    resources = [aws_dynamodb_table.invoices.arn]
  }

  statement {
    sid       = "AuditLog"
    actions   = ["dynamodb:Query", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.audit.arn]
  }

  # SecureString values use the AWS-managed aws/ssm key; decrypt only through SSM here.
  statement {
    sid       = "DecryptViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  # Only propose and execute write a SecureString (the rotated QuickBooks refresh token), and
  # writing one needs kms:Encrypt. The other roles only read.
  dynamic "statement" {
    for_each = contains(["propose", "execute"], each.key) ? [1] : []
    content {
      sid       = "EncryptViaSsm"
      actions   = ["kms:Encrypt"]
      resources = ["*"]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["ssm.${var.region}.amazonaws.com"]
      }
    }
  }

  dynamic "statement" {
    for_each = contains(["propose", "execute"], each.key) ? [1] : []
    content {
      sid       = "QuickBooksCredentials"
      actions   = ["ssm:GetParameter"]
      resources = ["${local.qbo_param}/client-id", "${local.qbo_param}/client-secret", "${local.qbo_param}/refresh-token"]
    }
  }

  # Intuit may rotate the refresh token on any refresh; the new one must be saved.
  dynamic "statement" {
    for_each = contains(["propose", "execute"], each.key) ? [1] : []
    content {
      sid       = "SaveRotatedRefreshToken"
      actions   = ["ssm:PutParameter"]
      resources = ["${local.qbo_param}/refresh-token"]
    }
  }

  dynamic "statement" {
    for_each = contains(["propose", "execute"], each.key) ? [1] : []
    content {
      sid       = "VendorMap"
      actions   = each.key == "execute" ? ["dynamodb:GetItem", "dynamodb:Scan", "dynamodb:PutItem"] : ["dynamodb:GetItem", "dynamodb:Scan"]
      resources = [aws_dynamodb_table.vendor_map.arn]
    }
  }

  dynamic "statement" {
    for_each = each.key == "propose" ? [1] : []
    content {
      sid       = "ReadApiKey"
      actions   = ["ssm:GetParameter"]
      resources = ["${local.ssm_arn}${var.api_key_param}"]
    }
  }

  dynamic "statement" {
    for_each = contains(["request-approval", "approval-web"], each.key) ? [1] : []
    content {
      sid       = "ReadApprovalKey"
      actions   = ["ssm:GetParameter"]
      resources = ["${local.ssm_arn}${var.approval_key_param}"]
    }
  }

  dynamic "statement" {
    for_each = contains(["request-approval", "approval-web"], each.key) ? [1] : []
    content {
      sid       = "ApprovalsTable"
      actions   = each.key == "request-approval" ? ["dynamodb:PutItem"] : ["dynamodb:GetItem", "dynamodb:UpdateItem"]
      resources = [aws_dynamodb_table.approvals.arn]
    }
  }

  dynamic "statement" {
    for_each = each.key == "request-approval" ? [1] : []
    content {
      sid       = "SendApprovalEmail"
      actions   = ["ses:SendEmail"]
      resources = [aws_sesv2_email_identity.approver.arn]
    }
  }

  dynamic "statement" {
    for_each = each.key == "approval-web" ? [1] : []
    content {
      sid       = "ResumeWorkflow"
      actions   = ["states:SendTaskSuccess", "states:SendTaskFailure"]
      resources = [local.pipeline_arn]
    }
  }
}

resource "aws_iam_role_policy" "m6" {
  for_each = local.m6_all
  name     = each.key
  role     = aws_iam_role.m6[each.key].id
  policy   = data.aws_iam_policy_document.m6[each.key].json
}
