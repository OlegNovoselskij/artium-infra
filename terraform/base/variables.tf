variable "project" {
  type    = string
  default = "atrium"
}

variable "region" {
  type    = string
  default = "eu-north-1"
}

# Where alerts are sent. The value lives in terraform.tfvars (ignored by git)
variable "alert_email" {
  type = string
}
