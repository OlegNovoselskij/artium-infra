# Built React app (contents of dist/). Lives in base: files stay between stand sessions.
# Private: only CloudFront reads it (bucket policy is in the stand stack, next to the distribution).
resource "aws_s3_bucket" "frontend" {
  bucket = "${var.project}-frontend-${local.account_id}"
}

resource "aws_s3_bucket_public_access_block" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
