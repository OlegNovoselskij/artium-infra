# Alerts go to this topic, the topic sends an email.
# After the first apply AWS sends a confirmation email: the subscription works only after the click.
resource "aws_sns_topic" "alerts" {
  name = "${var.project}-alerts"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# A file failed processing 3 times and landed in the DLQ
resource "aws_cloudwatch_metric_alarm" "ocr_dlq_not_empty" {
  alarm_name          = "${var.project}-ocr-dlq-not-empty"
  alarm_description   = "Messages in the OCR dead-letter queue: uploads failed processing"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.ocr_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# The Lambda threw an exception
resource "aws_cloudwatch_metric_alarm" "ocr_worker_errors" {
  alarm_name          = "${var.project}-ocr-worker-errors"
  alarm_description   = "OCR Lambda finished with an error"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.ocr_worker.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

# The backend could not save a processing result
resource "aws_cloudwatch_metric_alarm" "ocr_results_dlq_not_empty" {
  alarm_name          = "${var.project}-ocr-results-dlq-not-empty"
  alarm_description   = "Messages in the OCR results dead-letter queue: the backend could not save them"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = aws_sqs_queue.ocr_results_dlq.name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanThreshold"
  threshold           = 0
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}
