# ---- Approval email (ADR-0013) ---------------------------------------------------------
# SES sandbox: mail goes only to verified addresses. Creating this identity makes AWS send a
# verification email; the approver clicks its link once.
resource "aws_sesv2_email_identity" "approver" {
  email_identity = var.approver_email
}
