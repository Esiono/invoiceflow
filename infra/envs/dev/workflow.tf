# ---- Step Functions: the pipeline (v0.1: extract; M5-M6 add the agent and approval) ----

resource "aws_sfn_state_machine" "pipeline" {
  name     = "${local.name}-pipeline"
  role_arn = aws_iam_role.workflow.arn
  type     = "STANDARD" # needed later for the human-approval wait (up to a year)

  definition = jsonencode({
    Comment = "InvoiceFlow v0.1: extract one uploaded invoice"
    StartAt = "Extract"
    States = {
      Extract = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = aws_lambda_function.extract.arn
          "Payload.$"  = "$"
        }
        OutputPath = "$.Payload"
        # Retry only when Lambda itself failed to run the function. Errors inside the
        # handler already went through the SDK's retries and released the claim as
        # "failed"; re-running them blindly could pay for Claude again.
        Retry = [{
          ErrorEquals = [
            "Lambda.ServiceException",
            "Lambda.AWSLambdaException",
            "Lambda.SdkClientException",
            "Lambda.TooManyRequestsException",
          ]
          IntervalSeconds = 2
          MaxAttempts     = 3
          BackoffRate     = 2
          JitterStrategy  = "FULL"
        }]
        Catch = [{
          ErrorEquals = ["States.ALL"]
          ResultPath  = "$.error"
          Next        = "ExtractFailed"
        }]
        Next = "Route"
      }
      Route = {
        Type = "Choice"
        Choices = [
          { Variable = "$.status", StringEquals = "extracted", Next = "Extracted" },
          { Variable = "$.status", StringEquals = "needs_review", Next = "NeedsReview" },
        ]
        Default = "Done" # skipped, or a duplicate of an invoice already handled
      }
      Extracted     = { Type = "Succeed" }
      NeedsReview   = { Type = "Succeed" } # M6: human approval gate goes here
      Done          = { Type = "Succeed" }
      ExtractFailed = { Type = "Fail", Error = "ExtractFailed", Cause = "See the Extract step's error" }
    }
  })
}

# ---- EventBridge: every new file under inbox/ starts one workflow run ----------------

resource "aws_cloudwatch_event_rule" "inbox_upload" {
  name = "${local.name}-inbox-upload"
  event_pattern = jsonencode({
    source        = ["aws.s3"]
    "detail-type" = ["Object Created"]
    detail = {
      bucket = { name = [aws_s3_bucket.inbox.bucket] }
      object = { key = [{ prefix = local.inbox_prefix }] }
    }
  })
}

resource "aws_cloudwatch_event_target" "start_pipeline" {
  rule     = aws_cloudwatch_event_rule.inbox_upload.name
  arn      = aws_sfn_state_machine.pipeline.arn
  role_arn = aws_iam_role.events.arn

  # Pass only what the Lambda needs, not the whole S3 event.
  input_transformer {
    input_paths = {
      bucket = "$.detail.bucket.name"
      key    = "$.detail.object.key"
      etag   = "$.detail.object.etag"
    }
    input_template = <<-EOT
      {"bucket": <bucket>, "key": <key>, "etag": <etag>}
    EOT
  }
}
