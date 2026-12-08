output "inbox_bucket" {
  description = "Upload invoices to s3://<this>/inbox/"
  value       = aws_s3_bucket.inbox.bucket
}

output "invoices_table" {
  value = aws_dynamodb_table.invoices.name
}

output "state_machine_arn" {
  value = aws_sfn_state_machine.pipeline.arn
}

output "extract_function" {
  value = aws_lambda_function.extract.function_name
}
