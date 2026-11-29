output "private_bucket" {
  value = aws_s3_bucket.files["private"].bucket
}

output "public_bucket" {
  value = aws_s3_bucket.files["public"].bucket
}

output "ocr_queue_url" {
  value = aws_sqs_queue.ocr.url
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
