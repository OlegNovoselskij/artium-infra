resource "aws_lb" "main" {
  name               = "${var.project}-alb"
  load_balancer_type = "application"
  internal           = false # reachable from the internet
  security_groups    = [aws_security_group.alb.id]
  subnets            = aws_subnet.public[*].id
}

# List of healthy API containers. target_type "ip": Fargate tasks are registered by IP
resource "aws_lb_target_group" "api" {
  name                 = "${var.project}-api"
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.main.id
  deregistration_delay = 30 # seconds to finish in-flight requests before a task is removed

  # /health = "process is alive". Not /health/ready: if Valkey restarted,
  # all API tasks would be marked unhealthy and killed (cascading failure)
  health_check {
    path                = "/health"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}
