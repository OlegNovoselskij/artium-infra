# CI/CD access for GitHub Actions without stored keys (OIDC):
# GitHub issues a short-lived token for a workflow run, AWS checks which repo and branch
# it came from and gives temporary credentials of the matching role.

# GitHub puts immutable numeric IDs into the token subject:
#   repo:<owner>@<owner_id>/<repo>@<repo_id>:ref:refs/heads/main
# IDs never change, so a renamed or re-created repository with the same name can't take over the role.
# IDs come from https://api.github.com/repos/<owner>/<repo> (fields "id" and "owner.id").
locals {
  github_owner = "OlegNovoselskij@143404411"
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# Only the main branch of the given repository may assume the role
data "aws_iam_policy_document" "github_assume" {
  for_each = {
    backend  = "artium_backend@1383523318"
    frontend = "artium_frontend@1383533517"
    lambda   = "artium-infra@1383543757" # this repo: a hyphen, unlike the two above
  }

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${local.github_owner}/${each.value}:ref:refs/heads/main"]
    }
  }
}

# Image tag of the last backend build. CI writes it, the stand stack reads it on apply.
resource "aws_ssm_parameter" "backend_image_tag" {
  name  = "/${var.project}/backend/image_tag"
  type  = "String"
  value = "aa39c57"

  lifecycle {
    ignore_changes = [value] # owned by CI after creation
  }
}

# ---------- Backend: push image, run migrations, update ECS services ----------

resource "aws_iam_role" "github_backend" {
  name               = "${var.project}-github-backend"
  assume_role_policy = data.aws_iam_policy_document.github_assume["backend"].json
}

resource "aws_iam_role_policy" "github_backend" {
  name = "deploy"
  role = aws_iam_role.github_backend.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken" # registry login, has no resource-level control
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:DescribeImages",
        ]
        Resource = aws_ecr_repository.backend.arn
      },
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:PutParameter"]
        Resource = aws_ssm_parameter.backend_image_tag.arn
      },
      {
        Effect   = "Allow"
        Action   = ["ecs:DescribeTaskDefinition", "ecs:RegisterTaskDefinition", "ecs:DescribeServices", "ecs:DescribeTasks"]
        Resource = "*" # these actions don't support resource-level permissions
      },
      {
        Effect   = "Allow"
        Action   = ["ecs:RunTask", "ecs:UpdateService"]
        Resource = "*"
        Condition = {
          ArnEquals = { "ecs:cluster" = "arn:aws:ecs:${var.region}:${local.account_id}:cluster/${var.project}" }
        }
      },
      {
        # New task definition revisions keep the same roles: ECS must be allowed to hand them over
        Effect = "Allow"
        Action = "iam:PassRole"
        Resource = [
          "arn:aws:iam::${local.account_id}:role/${var.project}-ecs-execution",
          "arn:aws:iam::${local.account_id}:role/${var.project}-backend-task",
          "arn:aws:iam::${local.account_id}:role/${var.project}-document-worker-task",
        ]
        Condition = {
          StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" }
        }
      },
    ]
  })
}

# ---------- Frontend: upload the build to S3, refresh CloudFront ----------

resource "aws_iam_role" "github_frontend" {
  name               = "${var.project}-github-frontend"
  assume_role_policy = data.aws_iam_policy_document.github_assume["frontend"].json
}

resource "aws_iam_role_policy" "github_frontend" {
  name = "deploy"
  role = aws_iam_role.github_frontend.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.frontend.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.frontend.arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = "arn:aws:ssm:${var.region}:${local.account_id}:parameter/${var.project}/stand/cloudfront_distribution_id"
      },
      {
        Effect   = "Allow"
        Action   = "cloudfront:CreateInvalidation"
        Resource = "arn:aws:cloudfront::${local.account_id}:distribution/*"
      },
    ]
  })
}

# ---------- OCR Lambda: push image, point the function to it ----------

resource "aws_iam_role" "github_lambda" {
  name               = "${var.project}-github-lambda"
  assume_role_policy = data.aws_iam_policy_document.github_assume["lambda"].json
}

resource "aws_iam_role_policy" "github_lambda" {
  name = "deploy"
  role = aws_iam_role.github_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken" # registry login, has no resource-level control
        Resource = "*"
      },
      {
        Effect = "Allow"
        Action = [
          "ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
          "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
        ]
        Resource = aws_ecr_repository.ocr_worker.arn
      },
      {
        # only the code of this one function: CI can't change its role, memory or triggers
        Effect   = "Allow"
        Action   = ["lambda:UpdateFunctionCode", "lambda:GetFunction", "lambda:GetFunctionConfiguration"]
        Resource = aws_lambda_function.ocr_worker.arn
      },
    ]
  })
}
