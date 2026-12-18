# ---- Alerts: tell a person when an invoice needs them or a run fails ----------------------
# The topic carries IDs and state names only, never invoice data (ADR-0011). The email address is
# the approver's (var.approver_email). AWS sends one confirmation link; until it is clicked, no
# alert is delivered.

locals {
  alerts_topic_arn = "arn:aws:sns:${var.region}:${local.account_id}:${local.name}-alerts"

  # Alarm names are fixed, so the topic policy can name their ARNs without reading the alarms.
  alarm_names = {
    failed    = "${local.name}-pipeline-failed"
    timed_out = "${local.name}-pipeline-timed-out"
  }
}

resource "aws_sns_topic" "alerts" {
  name = "${local.name}-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.approver_email
}

data "aws_iam_policy_document" "alerts_topic" {
  statement {
    sid       = "CloudWatchAlarmsPublish"
    actions   = ["sns:Publish"]
    resources = [local.alerts_topic_arn]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [for n in values(local.alarm_names) : "arn:aws:cloudwatch:${var.region}:${local.account_id}:alarm:${n}"]
    }
  }
}

resource "aws_sns_topic_policy" "alerts" {
  arn    = aws_sns_topic.alerts.arn
  policy = data.aws_iam_policy_document.alerts_topic.json
}

# ExecutionsFailed counts runs that end in a Fail state (ExtractFailed, ApprovalFailed,
# ApprovalTimedOut) and runs that stop at Propose or Execute. ExecutionsTimedOut counts runs that
# hit a state-machine timeout (none is set today, so it is a safety net).
resource "aws_cloudwatch_metric_alarm" "pipeline_failed" {
  alarm_name          = local.alarm_names.failed
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = local.pipeline_arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "pipeline_timed_out" {
  alarm_name          = local.alarm_names.timed_out
  namespace           = "AWS/States"
  metric_name         = "ExecutionsTimedOut"
  dimensions          = { StateMachineArn = local.pipeline_arn }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}
