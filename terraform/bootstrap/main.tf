terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = "eu-north-1"

  # Tags added to every resource created by this provider
  default_tags {
    tags = {
      Project   = "atrium"
      ManagedBy = "terraform"
    }
  }
}

data "aws_caller_identity" "me" {}

# Bucket name must be globally unique, so we add the account id
resource "aws_s3_bucket" "tfstate" {
  bucket = "atrium-tfstate-${data.aws_caller_identity.me.account_id}"

  # Protects the state bucket from accidental terraform destroy
  lifecycle {
    prevent_destroy = true
  }
}

# Keeps old versions of the state file, so a broken state can be restored
resource "aws_s3_bucket_versioning" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  versioning_configuration {
    status = "Enabled"
  }
}

# Encrypts state at rest (it can contain secrets)
resource "aws_s3_bucket_server_side_encryption_configuration" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# State must never be public
resource "aws_s3_bucket_public_access_block" "tfstate" {
  bucket = aws_s3_bucket.tfstate.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

output "state_bucket" {
  value = aws_s3_bucket.tfstate.bucket
}
