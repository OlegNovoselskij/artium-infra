# Read outputs of the base stack (bucket names, ECR URL, app secret ARN)
# instead of copying them by hand
data "terraform_remote_state" "base" {
  backend = "s3"

  config = {
    bucket = "atrium-tfstate-537101771973"
    key    = "base/terraform.tfstate"
    region = "eu-north-1"
  }
}

locals {
  base = data.terraform_remote_state.base.outputs
}
