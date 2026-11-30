output "private_bucket" {
  value = aws_s3_bucket.files["private"].bucket
}

output "public_bucket" {
  value = aws_s3_bucket.files["public"].bucket
}

output "ocr_queue_url" {
  value = aws_sqs_queue.ocr.url
}

output "ocr_queue_arn" {
  value = aws_sqs_queue.ocr.arn
}

output "ocr_results_queue_url" {
  value = aws_sqs_queue.ocr_results.url
}

output "ocr_results_queue_arn" {
  value = aws_sqs_queue.ocr_results.arn
}

output "ocr_worker_name" {
  value = aws_lambda_function.ocr_worker.function_name
}
output "ocr_worker_repository_url" {
  value = aws_ecr_repository.ocr_worker.repository_url
}
output "backend_repository_url" {
  value = aws_ecr_repository.backend.repository_url
}

output "app_secret_arn" {
  value = aws_secretsmanager_secret.app.arn
}

# ---------- For CloudFront in the stand stack ----------

output "frontend_bucket" {
  value = aws_s3_bucket.frontend.bucket
}

output "frontend_bucket_arn" {
  value = aws_s3_bucket.frontend.arn
}

output "frontend_bucket_domain" {
  value = aws_s3_bucket.frontend.bucket_regional_domain_name
}

output "public_bucket_arn" {
  value = aws_s3_bucket.files["public"].arn
}

output "public_bucket_domain" {
  value = aws_s3_bucket.files["public"].bucket_regional_domain_name
}

output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "github_backend_role_arn" {
  value = aws_iam_role.github_backend.arn
}

output "github_frontend_role_arn" {
  value = aws_iam_role.github_frontend.arn
}
