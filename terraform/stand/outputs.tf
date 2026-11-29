output "vpc_id" {
  value = aws_vpc.main.id
}

output "public_subnet_ids" {
  value = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  value = aws_subnet.private[*].id
}

output "db_endpoint" {
  value = aws_db_instance.main.address
}

# ARN of the secret with the DB password (created by RDS in Secrets Manager)
output "db_secret_arn" {
  value = aws_db_instance.main.master_user_secret[0].secret_arn
}
