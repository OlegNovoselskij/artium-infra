# Docker image registry for the OCR Lambda
resource "aws_ecr_repository" "ocr_worker" {
  name                 = "${var.project}-ocr-worker"
  image_tag_mutability = "MUTABLE" # allows re-pushing the "latest" tag

  # Scan every pushed image for known vulnerabilities (free basic scanning)
  image_scanning_configuration {
    scan_on_push = true
  }
}

# Keep only the last 5 images, older ones are deleted automatically (storage costs money)
resource "aws_ecr_lifecycle_policy" "ocr_worker" {
  repository = aws_ecr_repository.ocr_worker.name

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

# Backend image: used by both the API and the email worker in ECS
resource "aws_ecr_repository" "backend" {
  name                 = "${var.project}-backend"
  image_tag_mutability = "IMMUTABLE" # a tag can't be overwritten: every image is tagged with a commit SHA

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "backend" {
  repository = aws_ecr_repository.backend.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep last 10 images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = 10
      }
      action = { type = "expire" }
    }]
  })
}
