# Both roles can be assumed only by ECS tasks
data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

# ---------- Execution role: rights of ECS itself to START the container ----------
# pull the image from ECR, write logs, read secrets and inject them as env vars

resource "aws_iam_role" "ecs_execution" {
  name               = "${var.project}-ecs-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

# AWS-managed policy: ECR pull + CloudWatch Logs
resource "aws_iam_role_policy_attachment" "ecs_execution" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# Only these secrets: app secret, the RDS password and the OpenAI key (injected into the document worker alone)
resource "aws_iam_role_policy" "ecs_execution_secrets" {
  name = "read-secrets"
  role = aws_iam_role.ecs_execution.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "secretsmanager:GetSecretValue"
      Resource = [
        local.base.app_secret_arn,
        aws_db_instance.main.master_user_secret[0].secret_arn,
        data.aws_secretsmanager_secret.openai.arn,
      ]
    }]
  })
}

# ---------- Task role: rights of OUR CODE while it runs ----------
# boto3 inside the container picks these credentials up automatically

resource "aws_iam_role" "backend_task" {
  name               = "${var.project}-backend-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "backend_task_s3" {
  name = "course-files"
  role = aws_iam_role.backend_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # head_bucket (readiness check) and listing for orphan cleanup
        Effect = "Allow"
        Action = "s3:ListBucket"
        Resource = [
          "arn:aws:s3:::${local.base.private_bucket}",
          "arn:aws:s3:::${local.base.public_bucket}",
        ]
      },
      {
        # read / upload (presigned URLs are signed with these rights) / delete files
        Effect = "Allow"
        Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = [
          "arn:aws:s3:::${local.base.private_bucket}/*",
          "arn:aws:s3:::${local.base.public_bucket}/*",
        ]
      },
    ]
  })
}

# The document worker has its own role: the processing queues and, of all files, only the LLM results
resource "aws_iam_role" "document_worker_task" {
  name               = "${var.project}-document-worker-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "document_worker_sqs" {
  name = "processing-queues"
  role = aws_iam_role.document_worker_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "sqs:SendMessage"
        Resource = [local.base.ocr_queue_arn, local.base.llm_queue_arn]
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = [local.base.ocr_results_queue_arn, local.base.llm_results_queue_arn]
      },
    ]
  })
}

# The worker reads the drafts to check them and the extracted texts to split them into chunks.
# Lecture files stay out of its reach.
resource "aws_iam_role_policy" "document_worker_llm_results" {
  name = "llm-results"
  role = aws_iam_role.document_worker_task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "s3:GetObject"
      Resource = [
        "arn:aws:s3:::${local.base.private_bucket}/llm-results/*",
        "arn:aws:s3:::${local.base.private_bucket}/ocr-results/*",
      ]
    }]
  })
}
