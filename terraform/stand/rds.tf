# Which subnets RDS may live in: the private ones (no internet access)
resource "aws_db_subnet_group" "main" {
  name       = "${var.project}-db"
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_instance" "main" {
  identifier     = "${var.project}-db"
  engine         = "postgres"
  engine_version = "16" # same major version as the Droplet prod
  instance_class = "db.t4g.micro"

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true

  db_name  = "atrium"
  username = "atrium"
  # AWS generates the password and stores it in Secrets Manager.
  # It never appears in code, state or logs.
  manage_master_user_password = true

  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  publicly_accessible    = false
  multi_az               = false # one instance is enough for a demo stand

  backup_retention_period = 1     # daily automated backup, kept 1 day
  skip_final_snapshot     = true  # stand is destroyed often, data comes from seed_demo
  deletion_protection     = false # allow terraform destroy
  apply_immediately       = true  # apply changes now, not in the maintenance window
}
