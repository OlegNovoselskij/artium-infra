# Alarms of the stand. They send to the SNS topic from the base stack (email).

# The backend answers with 5xx errors
resource "aws_cloudwatch_metric_alarm" "api_5xx" {
  alarm_name          = "${var.project}-api-5xx"
  alarm_description   = "Backend returned 5 or more server errors in 5 minutes"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_Target_5XX_Count"
  dimensions          = { LoadBalancer = aws_lb.main.arn_suffix }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 5
  treat_missing_data  = "notBreaching"
  alarm_actions       = [local.base.alerts_topic_arn]
  ok_actions          = [local.base.alerts_topic_arn]
}

# The ALB sees an API container that fails health checks
resource "aws_cloudwatch_metric_alarm" "api_unhealthy" {
  alarm_name        = "${var.project}-api-unhealthy"
  alarm_description = "An API container fails ALB health checks"
  namespace         = "AWS/ApplicationELB"
  metric_name       = "UnHealthyHostCount"
  dimensions = {
    LoadBalancer = aws_lb.main.arn_suffix
    TargetGroup  = aws_lb_target_group.api.arn_suffix
  }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3 # 3 minutes in a row, so a normal deploy does not trigger it
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [local.base.alerts_topic_arn]
  ok_actions          = [local.base.alerts_topic_arn]
}
