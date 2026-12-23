# ---- Step Functions: extract -> propose -> approve by email -> write once ------------------

resource "aws_sfn_state_machine" "pipeline" {
  name     = "${local.name}-pipeline"
  role_arn = aws_iam_role.workflow.arn
  type     = "STANDARD" # needed for the human-approval wait (7 days here; Standard allows up to a year)

  definition = jsonencode({
    Comment = "InvoiceFlow: extract, propose a bill, wait for a person, write it once"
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
          { Variable = "$.status", StringEquals = "extracted", Next = "Propose" },
          { Variable = "$.status", StringEquals = "needs_review", Next = "NeedsReview" },
        ]
        Default = "Done" # skipped, or a duplicate of an invoice already handled
      }
      # The agent drafts the bill; code checks it. Paid, so no retry on handler errors.
      # No Catch on Propose or Execute: a failure stops the run AT that step, so a redrive
      # (aws stepfunctions redrive-execution) restarts it. Catching into a Fail state made the
      # Fail state the failed step, and a redrive just failed again (found 2026-12-15).
      Propose = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = local.fn_arn["propose"]
          Payload = {
            "invoice_id.$"   = "$.invoice_id"
            "execution_id.$" = "$$.Execution.Id"
          }
        }
        OutputPath = "$.Payload"
        Retry      = [local.lambda_service_retry]
        Next       = "RouteProposal"
      }
      RouteProposal = {
        Type = "Choice"
        Choices = [
          { Variable = "$.status", StringEquals = "awaiting_approval", Next = "AskApproval" },
          { Variable = "$.status", StringEquals = "duplicate_run", Next = "Done" }, # another run has it
        ]
        Default = "NeedsReview" # duplicate, unknown vendor, lookalike, or the agent asked
      }
      # Callback task: the run pauses here until the approval page calls SendTaskSuccess
      # (approve) or SendTaskFailure (reject), or 7 days pass.
      AskApproval = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke.waitForTaskToken"
        Parameters = {
          FunctionName = local.fn_arn["request-approval"]
          Payload = {
            "invoice_id.$" = "$.invoice_id"
            "task_token.$" = "$$.Task.Token"
          }
        }
        TimeoutSeconds = 604800
        Retry          = [local.lambda_service_retry]
        Catch = [
          { ErrorEquals = ["Rejected"], ResultPath = "$.error", Next = "Rejected" },
          { ErrorEquals = ["States.Timeout"], ResultPath = "$.error", Next = "ApprovalTimedOut" },
          { ErrorEquals = ["States.ALL"], ResultPath = "$.error", Next = "ApprovalFailed" },
        ]
        Next = "Execute"
      }
      # Safe to retry: QuickBooks gets requestid = invoice ID, so a repeat can't make a second bill.
      Execute = {
        Type     = "Task"
        Resource = "arn:aws:states:::lambda:invoke"
        Parameters = {
          FunctionName = local.fn_arn["execute"]
          Payload      = { "invoice_id.$" = "$.invoice_id" }
        }
        OutputPath = "$.Payload"
        Retry = [
          local.lambda_service_retry,
          { ErrorEquals = ["ProcessingError"], IntervalSeconds = 5, MaxAttempts = 2, BackoffRate = 2 },
        ]
        Next = "RouteWrite"
      }
      RouteWrite = {
        Type    = "Choice"
        Choices = [{ Variable = "$.status", StringEquals = "written", Next = "Written" }]
        Default = "NeedsReview" # the books changed during the wait
      }
      # A person has to look at this invoice: email the alerts topic with IDs only (no invoice
      # data, ADR-0011). ResultPath null keeps the run's output as the step before it.
      NeedsReview = {
        Type     = "Task"
        Resource = "arn:aws:states:::sns:publish"
        Parameters = {
          TopicArn    = local.alerts_topic_arn
          "Message.$" = "States.Format('Invoice {} needs review. State: {}. Execution: {}', $.invoice_id, $$.State.Name, $$.Execution.Id)"
        }
        ResultPath = null
        Next       = "ReviewRequested"
      }
      Written          = { Type = "Succeed" }
      Rejected         = { Type = "Succeed" }
      ReviewRequested  = { Type = "Succeed" }
      Done             = { Type = "Succeed" }
      ExtractFailed    = { Type = "Fail", Error = "ExtractFailed", Cause = "See the Extract step's error" }
      ApprovalFailed   = { Type = "Fail", Error = "ApprovalFailed", Cause = "See the AskApproval step's error" }
      ApprovalTimedOut = { Type = "Fail", Error = "ApprovalTimedOut", Cause = "No decision within 7 days" }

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

locals {
  # Retry only when Lambda itself failed to run the function, never on handler errors.
  lambda_service_retry = {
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
  }
}
