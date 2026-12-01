# LLM worker: makes study material drafts from the extracted text of a lecture.
#
#   job -> SQS llm -> Lambda llm-worker -> S3 llm-results/ -> SQS llm-results -> backend (a later step)
#
# A separate function from the text extraction one: other dependencies, a long timeout, access to a
# paid external API and its own limits.
#
# The first apply has two stages, because a container Lambda can't be created before its image exists:
#   1. terraform apply -target=... (registry, secret, rights of CI), then CI pushes the first image
#   2. terraform apply (everything else)

locals {
  llm_worker_name = "${var.project}-llm-worker"
  llm_timeout     = 420 # 2 attempts of the generator x 2 attempts of the SDK x 60 s, plus pauses
  # Built from the name, not taken from the resource: CI needs the rights before the function exists
  llm_worker_arn = "arn:aws:lambda:${var.region}:${local.account_id}:function:${var.project}-llm-worker"
}

# ---------- Image registry ----------

resource "aws_ecr_repository" "llm_worker" {
  name                 = local.llm_worker_name
  image_tag_mutability = "MUTABLE" # allows re-pushing the "latest" tag

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "llm_worker" {
  repository = aws_ecr_repository.llm_worker.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep last 5 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 5
      }
      action = { type = "expire" }
    }]
  })
}

# ---------- Secret ----------

# Only the empty container. The value (the OpenAI API key as plain text) is put by hand,
# so it never appears in code, state or chat.
resource "aws_secretsmanager_secret" "openai" {
  name        = "${var.project}/openai"
  description = "OpenAI API key of the LLM worker (plain text)"
}

# ---------- Rights of CI: push the image, point the function to it ----------

resource "aws_iam_role_policy" "github_llm" {
  name = "deploy-llm"
  role = aws_iam_role.github_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
        ]
        Resource = aws_ecr_repository.llm_worker.arn
      },
      {
        Effect   = "Allow"
        Action   = ["lambda:UpdateFunctionCode", "lambda:GetFunction", "lambda:GetFunctionConfiguration"]
        Resource = local.llm_worker_arn
      },
    ]
  })
}

# ---------- Queues ----------

resource "aws_sqs_queue" "llm_dlq" {
  name                      = "${var.project}-llm-dlq"
  message_retention_seconds = 1209600 # 14 days
}

resource "aws_sqs_queue" "llm" {
  name                      = "${var.project}-llm"
  message_retention_seconds = 1209600

  # AWS recommends at least 6x the function timeout. After a failure the function shortens
  # the wait for this message itself (RETRY_DELAYS in handler.py).
  visibility_timeout_seconds = 6 * local.llm_timeout

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.llm_dlq.arn
    maxReceiveCount     = 5 # the AWS recommendation for Lambda
  })
}

resource "aws_sqs_queue" "llm_results_dlq" {
  name                      = "${var.project}-llm-results-dlq"
  message_retention_seconds = 1209600
}

# Read by the document worker of the backend. The materials themselves stay in S3.
resource "aws_sqs_queue" "llm_results" {
  name                       = "${var.project}-llm-results"
  message_retention_seconds  = 1209600
  visibility_timeout_seconds = 60

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.llm_results_dlq.arn
    maxReceiveCount     = 10
  })
}

# ---------- Role of the function ----------

resource "aws_iam_role" "llm_worker" {
  name = local.llm_worker_name

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# Least privilege: its own queue, its own results, one secret. No access to the original files.
resource "aws_iam_role_policy" "llm_worker" {
  name = "llm-worker"
  role = aws_iam_role.llm_worker.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]
        Resource = aws_sqs_queue.llm.arn
      },
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = aws_sqs_queue.llm_results.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.files["private"].arn}/ocr-results/*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.files["private"].arn}/llm-results/*"
      },
      {
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.files["private"].arn
        Condition = { StringLike = { "s3:prefix" = "llm-results/*" } }
      },
      {
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = aws_secretsmanager_secret.openai.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.llm_worker.arn}:*"
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "llm_worker" {
  name              = "/aws/lambda/${local.llm_worker_name}"
  retention_in_days = 7
}

# ---------- Function ----------

# Used only when the function is created. Later releases are done by CI
# (.github/workflows/llm-worker.yml), which also moves the "latest" tag.
data "aws_ecr_image" "llm_worker" {
  repository_name = aws_ecr_repository.llm_worker.name
  image_tag       = "latest"
}

# Not in a VPC: it reaches the internet (OpenAI) without a NAT gateway
resource "aws_lambda_function" "llm_worker" {
  function_name = local.llm_worker_name
  role          = aws_iam_role.llm_worker.arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.llm_worker.repository_url}@${data.aws_ecr_image.llm_worker.image_digest}"
  architectures = ["x86_64"]
  timeout       = local.llm_timeout
  memory_size   = 512 # it mostly waits for the answer; more memory also means a faster start

  environment {
    variables = {
      FILES_BUCKET         = aws_s3_bucket.files["private"].bucket
      JOBS_QUEUE_URL       = aws_sqs_queue.llm.url
      RESULTS_QUEUE_URL    = aws_sqs_queue.llm_results.url
      OPENAI_SECRET_ARN    = aws_secretsmanager_secret.openai.arn # the address of the secret, not the key
      LLM_MODEL            = var.llm_model
      LLM_REASONING_EFFORT = var.llm_reasoning_effort
    }
  }

  lifecycle {
    ignore_changes = [image_uri] # CI owns the code version
  }

  depends_on = [aws_iam_role_policy.llm_worker, aws_cloudwatch_log_group.llm_worker]
}

resource "aws_lambda_event_source_mapping" "llm_worker" {
  event_source_arn = aws_sqs_queue.llm.arn
  function_name    = aws_lambda_function.llm_worker.arn
  batch_size       = 1

  # At most 2 jobs at the same time: protects the budget and the rate limits of the provider.
  # 2 is the smallest value AWS allows. Other jobs wait in the queue.
  scaling_config {
    maximum_concurrency = 2
  }
}

# ---------- Alerts ----------

resource "aws_cloudwatch_metric_alarm" "llm_dlq_not_empty" {
  alarm_name          = "${var.project}-llm-dlq-not-empty"
  alarm_description   = "Messages in the LLM dead-letter queue: study material jobs failed"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.llm_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "llm_worker_errors" {
  alarm_name          = "${var.project}-llm-worker-errors"
  alarm_description   = "LLM Lambda finished with an error"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.llm_worker.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# ---------- Outputs ----------

output "llm_queue_url" {
  value = aws_sqs_queue.llm.url
}

output "llm_results_queue_url" {
  value = aws_sqs_queue.llm_results.url
}

# For the rights of the document worker on the stand
output "llm_queue_arn" {
  value = aws_sqs_queue.llm.arn
}

output "llm_results_queue_arn" {
  value = aws_sqs_queue.llm_results.arn
}

# A generated draft that the backend could not apply: the teacher would wait forever
resource "aws_cloudwatch_metric_alarm" "llm_results_dlq_not_empty" {
  alarm_name          = "${var.project}-llm-results-dlq-not-empty"
  alarm_description   = "LLM results that the backend could not apply"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.llm_results_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
