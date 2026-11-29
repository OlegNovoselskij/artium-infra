# Backend secrets (SECRET_KEY, ADMIN_SESSION_SECRET) as one JSON secret.
# Lives in base, so the values survive "terraform destroy" of the stand.
# Terraform creates only the empty container; the value is put with the AWS CLI,
# so it never appears in code, state or chat.
resource "aws_secretsmanager_secret" "app" {
  name        = "${var.project}/app"
  description = "Atrium backend secrets (JSON: SECRET_KEY, ADMIN_SESSION_SECRET)"
}
