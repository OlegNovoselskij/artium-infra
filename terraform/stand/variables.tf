variable "project" {
  type    = string
  default = "atrium"
}

variable "vpc_cidr" {
  type    = string
  default = "10.0.0.0/16"
}

variable "region" {
  type    = string
  default = "eu-north-1"
}

# Tag of the backend image in ECR (short commit SHA). Passed on apply:
# terraform apply -var="backend_image_tag=abc1234"
variable "backend_image_tag" {
  type = string
}
