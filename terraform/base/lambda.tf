locals {
  ocr_worker_name = "${var.project}-ocr-worker"
}

# Used only when the function is created. Later releases are done by CI
# (.github/workflows/ocr-worker.yml), which also moves the "latest" tag.
data "aws_ecr_image" "ocr_worker" {
  repository_name = aws_ecr_repository.ocr_worker.name
  image_tag       = "latest"
}

# Role the Lambda runs as
resource "aws_iam_role" "ocr_worker" {
  name = local.ocr_worker_name

  # Trust policy: only the Lambda service can assume this role
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# AWS-managed policy: read/delete messages from SQS + write logs
resource "aws_iam_role_policy_attachment" "ocr_worker_sqs" {
  role       = aws_iam_role.ocr_worker.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaSQSQueueExecutionRole"
}

# Least privilege: read uploads and course materials, write results, read and write statuses, report back
resource "aws_iam_role_policy" "ocr_worker_s3" {
  name = "ocr-files"
  role = aws_iam_role.ocr_worker.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "s3:GetObject"
        Resource = [
          "${aws_s3_bucket.files["private"].arn}/ocr-uploads/*",
          "${aws_s3_bucket.files["private"].arn}/courses/*/material/*", # not videos
        ]
      },
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = aws_sqs_queue.ocr_results.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.files["private"].arn}/ocr-results/*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.files["private"].arn}/ocr-status/*"
      },
      {
        # Lets the code check whether a status exists, only inside this prefix
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = aws_s3_bucket.files["private"].arn
        Condition = { StringLike = { "s3:prefix" = "ocr-status/*" } }
      },
    ]
  })
}

# Without this, logs are kept forever
resource "aws_cloudwatch_log_group" "ocr_worker" {
  name              = "/aws/lambda/${local.ocr_worker_name}"
  retention_in_days = 7
}

resource "aws_lambda_function" "ocr_worker" {
  function_name = local.ocr_worker_name
  role          = aws_iam_role.ocr_worker.arn
  package_type  = "Image" # runtime and handler are defined inside the image
  image_uri     = "${aws_ecr_repository.ocr_worker.repository_url}@${data.aws_ecr_image.ocr_worker.image_digest}"
  architectures = ["x86_64"]
  timeout       = 120  # a long PDF is read page by page
  memory_size   = 1024 # more memory also gives more CPU: reading PDF pages is CPU work

  environment {
    variables = {
      RESULTS_QUEUE_URL = aws_sqs_queue.ocr_results.url
    }
  }

  # CI owns the code version: without this "terraform apply" would change the image too
  lifecycle {
    ignore_changes = [image_uri]
  }

  depends_on = [
    aws_iam_role_policy_attachment.ocr_worker_sqs,
    aws_iam_role_policy.ocr_worker_s3,
    aws_cloudwatch_log_group.ocr_worker,
  ]
}

# Lambda polls the queue and gets messages one by one
resource "aws_lambda_event_source_mapping" "ocr_worker" {
  event_source_arn = aws_sqs_queue.ocr.arn
  function_name    = aws_lambda_function.ocr_worker.arn
  batch_size       = 1
}
