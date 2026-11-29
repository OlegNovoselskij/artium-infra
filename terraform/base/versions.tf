terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    # Packs Lambda source code into a zip
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
  }

  # Remote state: stored in the bucket created by the bootstrap stack
  backend "s3" {
    bucket       = "atrium-tfstate-537101771973"
    key          = "base/terraform.tfstate"
    region       = "eu-north-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "eu-north-1"

  default_tags {
    tags = {
      Project   = "atrium"
      ManagedBy = "terraform"
      Stack     = "base"
    }
  }
}
