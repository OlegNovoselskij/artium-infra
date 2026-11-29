terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }

  # Separate state from base: destroy here never touches base resources
  backend "s3" {
    bucket       = "atrium-tfstate-537101771973"
    key          = "stand/terraform.tfstate"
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
      Stack     = "stand"
    }
  }
}
