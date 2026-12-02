# Last image tag built by CI (written by the GitHub Actions workflow)
data "aws_ssm_parameter" "backend_image_tag" {
  name = "/${var.project}/backend/image_tag"
}

resource "aws_ecs_cluster" "main" {
  name = var.project
}

# stdout of all containers, 7 days
resource "aws_cloudwatch_log_group" "ecs" {
  name              = "/ecs/${var.project}"
  retention_in_days = 7
}

# The secret lives in base (base/llm.tf), its value is put by hand
data "aws_secretsmanager_secret" "openai" {
  name = "${var.project}/openai"
}

locals {
  backend_image = "${local.base.backend_repository_url}:${coalesce(var.backend_image_tag, data.aws_ssm_parameter.backend_image_tag.insecure_value)}"
  alb_url       = "http://${aws_lb.main.dns_name}"

  # Plain config (not secret), same names as in .env.production
  backend_env = {
    APP_ENV    = "production"
    LOG_FORMAT = "json"
    LOG_LEVEL  = "INFO"

    DB_HOST = aws_db_instance.main.address
    DB_PORT = "5432"
    DB_NAME = aws_db_instance.main.db_name
    DB_USER = aws_db_instance.main.username

    VALKEY_URL = "redis://valkey.${aws_service_discovery_private_dns_namespace.main.name}:6379/0"

    S3_USE_IAM_ROLE    = "true" # no endpoint and keys: regional S3 + task role
    S3_REGION          = var.region
    S3_BUCKET          = local.base.private_bucket
    S3_PUBLIC_BUCKET   = local.base.public_bucket
    S3_PUBLIC_BASE_URL = "${local.site_url}/media" # covers through CloudFront
    S3_AUTO_SETUP      = "false"                                                              # buckets are managed by Terraform

    EMAIL_PROVIDER      = "console" # codes go to CloudWatch logs, not shared with prod Resend limit
    FRONTEND_URL        = local.site_url
    ALLOWED_ORIGINS     = "${local.site_url},http://localhost:5173" # local frontend may still call the AWS API
    PUBLIC_API_URL      = local.site_url
    ADMIN_COOKIE_SECURE = "true" # site is HTTPS through CloudFront

    # The API needs them only to know that processing is on; SQS rights belong to the document worker
    DOCUMENT_JOBS_QUEUE_URL    = local.base.ocr_queue_url
    DOCUMENT_RESULTS_QUEUE_URL = local.base.ocr_results_queue_url
    SQS_REGION                 = var.region

    # Study material drafts: the same worker, the queues of the LLM Lambda
    LLM_JOBS_QUEUE_URL    = local.base.llm_queue_url
    LLM_RESULTS_QUEUE_URL = local.base.llm_results_queue_url

    # Quiz agents: the API checks the flag before it accepts a run, the quiz worker does the work
    QUIZ_AGENTS_ENABLED = "true"
  }

  backend_environment = [for name, value in local.backend_env : { name = name, value = value }]

  # Injected by ECS at start from Secrets Manager. "<arn>:<json key>::"
  backend_secrets = [
    { name = "DB_PASSWORD", valueFrom = "${aws_db_instance.main.master_user_secret[0].secret_arn}:password::" },
    { name = "SECRET_KEY", valueFrom = "${local.base.app_secret_arn}:SECRET_KEY::" },
    { name = "ADMIN_SESSION_SECRET", valueFrom = "${local.base.app_secret_arn}:ADMIN_SESSION_SECRET::" },
  ]

  # For the two containers that call OpenAI for vectors: the document worker (chunks) and the API (a search query).
  # The email worker does not get the key. The secret is plain text.
  openai_secrets = concat(local.backend_secrets, [
    { name = "OPENAI_API_KEY", valueFrom = data.aws_secretsmanager_secret.openai.arn },
  ])

  log_options = {
    "awslogs-group"  = aws_cloudwatch_log_group.ecs.name
    "awslogs-region" = var.region
  }

  task_network = {
    subnets          = aws_subnet.public[*].id
    security_groups  = [aws_security_group.ecs.id]
    assign_public_ip = true # needed to pull images without a NAT gateway
  }
}

# ---------- Task definitions: "recipes" of containers ----------

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.project}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc" # each task gets its own IP in the VPC
  cpu                      = 512      # 0.5 vCPU
  memory                   = 1024     # 1 GB
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.backend_task.arn

  container_definitions = jsonencode([{
    name         = "api"
    image        = local.backend_image
    essential    = true
    portMappings = [{ containerPort = 8000, protocol = "tcp" }]
    environment  = local.backend_environment
    secrets      = local.openai_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = merge(local.log_options, { "awslogs-stream-prefix" = "api" })
    }
  }])
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${var.project}-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.backend_task.arn

  container_definitions = jsonencode([{
    name        = "worker"
    image       = local.backend_image
    essential   = true
    command     = ["python", "-m", "app.worker"] # same image, different command (as in docker-compose.prod.yml)
    environment = local.backend_environment
    secrets     = local.backend_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = merge(local.log_options, { "awslogs-stream-prefix" = "worker" })
    }
  }])
}

# Sends jobs to the OCR and LLM Lambdas and saves the results (app/document_worker.py)
resource "aws_ecs_task_definition" "document_worker" {
  family                   = "${var.project}-document-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.document_worker_task.arn

  container_definitions = jsonencode([{
    name        = "document-worker"
    image       = local.backend_image
    essential   = true
    command     = ["python", "-m", "app.document_worker"]
    environment = local.backend_environment
    secrets     = local.openai_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = merge(local.log_options, { "awslogs-stream-prefix" = "document-worker" })
    }
  }])
}

# The agents that write quiz questions (app/quiz_worker.py). Talks only to the database and OpenAI: no AWS rights,
# so no task role. The memory is larger than in the other workers: the graph and its checkpointer live here.
resource "aws_ecs_task_definition" "quiz_worker" {
  family                   = "${var.project}-quiz-worker"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 1024
  execution_role_arn       = aws_iam_role.ecs_execution.arn

  container_definitions = jsonencode([{
    name        = "quiz-worker"
    image       = local.backend_image
    essential   = true
    command     = ["python", "-m", "app.quiz_worker"]
    environment = local.backend_environment
    secrets     = local.openai_secrets
    logConfiguration = {
      logDriver = "awslogs"
      options   = merge(local.log_options, { "awslogs-stream-prefix" = "quiz-worker" })
    }
  }])
}

resource "aws_ecs_task_definition" "valkey" {
  family                   = "${var.project}-valkey"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.ecs_execution.arn # only for logs and image pull

  container_definitions = jsonencode([{
    name         = "valkey"
    image        = "valkey/valkey:9.1.1-alpine" # official image, same as on the Droplet
    essential    = true
    command      = ["valkey-server", "--save", "", "--appendonly", "no", "--maxmemory", "128mb", "--maxmemory-policy", "volatile-lru"]
    portMappings = [{ containerPort = 6379, protocol = "tcp" }]
    logConfiguration = {
      logDriver = "awslogs"
      options   = merge(local.log_options, { "awslogs-stream-prefix" = "valkey" })
    }
  }])
}

# ---------- Services: "keep N copies of the recipe running" ----------

resource "aws_ecs_service" "valkey" {
  name            = "valkey"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.valkey.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = local.task_network.subnets
    security_groups  = local.task_network.security_groups
    assign_public_ip = local.task_network.assign_public_ip
  }

  # Registers the task IP as valkey.atrium.local
  service_registries {
    registry_arn = aws_service_discovery_service.valkey.arn
  }
}

resource "aws_ecs_service" "api" {
  name                              = "api"
  cluster                           = aws_ecs_cluster.main.id
  task_definition                   = aws_ecs_task_definition.api.arn
  desired_count                     = 1
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 60 # time to boot before ALB health checks count

  network_configuration {
    subnets          = local.task_network.subnets
    security_groups  = local.task_network.security_groups
    assign_public_ip = local.task_network.assign_public_ip
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }

  # New version never becomes healthy -> ECS rolls back automatically
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  # The target group must be attached to a listener before the service uses it
  depends_on = [aws_lb_listener.http, aws_ecs_service.valkey]
}

resource "aws_ecs_service" "worker" {
  name            = "worker"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.worker.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = local.task_network.subnets
    security_groups  = local.task_network.security_groups
    assign_public_ip = local.task_network.assign_public_ip
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_ecs_service.valkey]
}

# No load balancer: nothing connects to it, it only makes outgoing calls to SQS and the database
resource "aws_ecs_service" "document_worker" {
  name            = "document-worker"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.document_worker.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = local.task_network.subnets
    security_groups  = local.task_network.security_groups
    assign_public_ip = local.task_network.assign_public_ip
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_iam_role_policy.document_worker_sqs]
}

# Runs the quiz agents. A run waits for a teacher between rounds, but the worker does not: the state of the graph is in
# the database, so a restart of this service loses nothing.
resource "aws_ecs_service" "quiz_worker" {
  name            = "quiz-worker"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.quiz_worker.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = local.task_network.subnets
    security_groups  = local.task_network.security_groups
    assign_public_ip = local.task_network.assign_public_ip
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  depends_on = [aws_ecs_service.valkey]
}
