variable "project" {
  type    = string
  default = "atrium"
}

# Origins allowed to upload files directly from the browser
variable "cors_allowed_origins" {
  type    = list(string)
  default = ["http://localhost:5173"]
}
