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

# The model is configuration: providers retire models. A change needs only "terraform apply".
variable "llm_model" {
  type    = string
  default = "gpt-6-luna"
}

variable "llm_reasoning_effort" {
  type    = string
  default = "low" # the quality of the prompt was checked with this value
}
