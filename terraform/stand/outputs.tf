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

output "alb_url" {
  value = local.alb_url
}

output "ecs_cluster" {
  value = aws_ecs_cluster.main.name
}

# Used to run one-off tasks (migrations, seed) with aws ecs run-task
output "run_task_network" {
  value = "awsvpcConfiguration={subnets=[${join(",", aws_subnet.public[*].id)}],securityGroups=[${aws_security_group.ecs.id}],assignPublicIp=ENABLED}"
}

output "site_url" {
  value = local.site_url
}

# For cache invalidation after a frontend upload
output "cloudfront_distribution_id" {
  value = aws_cloudfront_distribution.main.id
}
