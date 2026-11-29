# Private DNS inside the VPC: ECS registers the Valkey task as valkey.atrium.local
# and updates the record when the task restarts with a new IP
resource "aws_service_discovery_private_dns_namespace" "main" {
  name = "${var.project}.local"
  vpc  = aws_vpc.main.id
}

resource "aws_service_discovery_service" "valkey" {
  name          = "valkey"
  force_destroy = true # allow destroy while instances are still registered

  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.main.id
    routing_policy = "MULTIVALUE"

    dns_records {
      type = "A"
      ttl  = 10 # short TTL: a restarted task is found quickly
    }
  }
}
