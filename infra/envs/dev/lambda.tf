# ---- Extract Lambda: XML parse or Claude (API by default, ADR-0010), then validate and store --------------

resource "aws_cloudwatch_log_group" "extract" {
  name              = "/aws/lambda/${local.name}-extract"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "extract" {
  function_name    = "${local.name}-extract"
  role             = aws_iam_role.extract.arn
  runtime          = "python3.12"
  architectures    = ["arm64"] # Graviton: about 20% cheaper per second than x86
  handler          = "invoiceflow.handlers.extract.handler"
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  memory_size      = 512
  timeout          = 120 # a Haiku call plus a Sonnet fallback takes well under a minute

  environment {
    variables = {
      TABLE_NAME              = aws_dynamodb_table.invoices.name
      LLM_PROVIDER            = var.llm_provider
      ANTHROPIC_API_KEY_PARAM = var.api_key_param # the name only; the value stays in SSM
    }
  }

  depends_on = [aws_cloudwatch_log_group.extract]
}
