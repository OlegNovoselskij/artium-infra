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
