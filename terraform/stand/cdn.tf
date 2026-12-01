# CloudFront: one HTTPS address for the whole site
#   /api/*, /admin*  -> backend (ALB)
#   /media/*         -> course covers (public S3 bucket)
#   everything else  -> React app (frontend S3 bucket)

locals {
  site_url = "https://${aws_cloudfront_distribution.main.domain_name}"
}

# AWS-managed policies, looked up by name
data "aws_cloudfront_cache_policy" "optimized" {
  name = "Managed-CachingOptimized" # cache static files at the edge
}

data "aws_cloudfront_cache_policy" "disabled" {
  name = "Managed-CachingDisabled" # never cache API responses
}

# Pass all viewer headers (Authorization, Host), cookies, query and CloudFront-* headers to the API.
# Host = the CloudFront domain, CloudFront-Forwarded-Proto = https: the app builds correct URLs
# (redirects and static files of the admin panel) instead of http://<ALB address>.
data "aws_cloudfront_origin_request_policy" "all_viewer_and_cloudfront" {
  name = "Managed-AllViewerAndCloudFrontHeaders-2022-06"
}

data "aws_cloudfront_response_headers_policy" "security" {
  name = "Managed-SecurityHeadersPolicy" # HSTS, X-Frame-Options, X-Content-Type-Options...
}

# Lets CloudFront read private buckets with signed requests (Origin Access Control)
resource "aws_cloudfront_origin_access_control" "s3" {
  name                              = "${var.project}-s3"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# React routes (/courses/5) have no file in S3: serve index.html, React Router takes over.
# A function, not an "error 404 -> index.html" rule: that rule would also replace API errors.
resource "aws_cloudfront_function" "spa" {
  name    = "${var.project}-spa-rewrite"
  runtime = "cloudfront-js-2.0"
  publish = true
  code    = <<-EOT
    function handler(event) {
      var request = event.request;
      var lastSegment = request.uri.split('/').pop();
      if (lastSegment.indexOf('.') === -1) {
        request.uri = '/index.html';
      }
      return request;
    }
  EOT
}

# /media/courses/1/cover/x.jpg -> courses/1/cover/x.jpg in the public bucket
resource "aws_cloudfront_function" "media" {
  name    = "${var.project}-media-prefix"
  runtime = "cloudfront-js-2.0"
  publish = true
  code    = <<-EOT
    function handler(event) {
      var request = event.request;
      request.uri = request.uri.replace(/^\/media/, '');
      return request;
    }
  EOT
}

resource "aws_cloudfront_distribution" "main" {
  enabled             = true
  comment             = "${var.project} stand"
  default_root_object = "index.html"
  price_class         = "PriceClass_100" # edge locations in Europe and North America only (cheapest)

  origin {
    origin_id                = "frontend"
    domain_name              = local.base.frontend_bucket_domain
    origin_access_control_id = aws_cloudfront_origin_access_control.s3.id
  }

  origin {
    origin_id                = "media"
    domain_name              = local.base.public_bucket_domain
    origin_access_control_id = aws_cloudfront_origin_access_control.s3.id
  }

  origin {
    origin_id   = "api"
    domain_name = aws_lb.main.dns_name

    custom_origin_config {
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "http-only" # CloudFront -> ALB over HTTP (ALB has no certificate)
      origin_ssl_protocols   = ["TLSv1.2"]
      # How long CloudFront waits for the API (30 by default). An answer of the chat model may take
      # longer than that (app/rag/model.py in the backend), and the user would get 504
      origin_read_timeout = 60
    }
  }

  # Everything that matches no rule below: the React app
  default_cache_behavior {
    target_origin_id           = "frontend"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = data.aws_cloudfront_cache_policy.optimized.id
    response_headers_policy_id = data.aws_cloudfront_response_headers_policy.security.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.spa.arn
    }
  }

  # Backend API (including the WebSocket at /api/v1/ws)
  ordered_cache_behavior {
    path_pattern             = "/api/*"
    target_origin_id         = "api"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
    cached_methods           = ["GET", "HEAD"]
    compress                 = true
    cache_policy_id          = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_and_cloudfront.id
  }

  # Admin panel (SQLAdmin)
  ordered_cache_behavior {
    path_pattern             = "/admin*"
    target_origin_id         = "api"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"]
    cached_methods           = ["GET", "HEAD"]
    compress                 = true
    cache_policy_id          = data.aws_cloudfront_cache_policy.disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_and_cloudfront.id
  }

  # Course covers
  ordered_cache_behavior {
    path_pattern           = "/media/*"
    target_origin_id       = "media"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    cache_policy_id        = data.aws_cloudfront_cache_policy.optimized.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.media.arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  # Free certificate for *.cloudfront.net
  viewer_certificate {
    cloudfront_default_certificate = true
  }
}

# ---------- Bucket policies: only this distribution may read ----------

data "aws_iam_policy_document" "cloudfront_read" {
  for_each = {
    frontend = local.base.frontend_bucket_arn
    media    = local.base.public_bucket_arn
  }

  statement {
    actions   = ["s3:GetObject"]
    resources = ["${each.value}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.main.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "frontend" {
  bucket = local.base.frontend_bucket
  policy = data.aws_iam_policy_document.cloudfront_read["frontend"].json
}

resource "aws_s3_bucket_policy" "media" {
  bucket = local.base.public_bucket
  policy = data.aws_iam_policy_document.cloudfront_read["media"].json
}

# ---------- CORS for direct browser uploads (presigned PUT) ----------
# Here and not in base: the allowed origin is the CloudFront address of this stand

resource "aws_s3_bucket_cors_configuration" "files" {
  for_each = toset([local.base.private_bucket, local.base.public_bucket])
  bucket   = each.value

  cors_rule {
    allowed_methods = ["GET", "PUT", "HEAD"]
    allowed_origins = [local.site_url, "http://localhost:5173"]
    allowed_headers = ["*"]
    expose_headers  = ["ETag"]
    max_age_seconds = 3600
  }
}

# The frontend CI reads it to refresh the cache; disappears with the stand, so CI skips the step
resource "aws_ssm_parameter" "cloudfront_distribution_id" {
  name  = "/${var.project}/stand/cloudfront_distribution_id"
  type  = "String"
  value = aws_cloudfront_distribution.main.id
}
