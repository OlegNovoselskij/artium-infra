# Messages that failed processing 3 times end up here
resource "aws_sqs_queue" "ocr_dlq" {
  name                      = "${var.project}-ocr-dlq"
  message_retention_seconds = 1209600 # 14 days, time to investigate
}

resource "aws_sqs_queue" "ocr" {
  name = "${var.project}-ocr"

  # Must be >= 6x Lambda timeout (AWS recommendation), otherwise
  # a message may become visible again while still being processed
  visibility_timeout_seconds = 180

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.ocr_dlq.arn
    maxReceiveCount     = 3
  })
}

# ---------- Results: Lambda -> backend document worker ----------

# A result the document worker could not save ends up here
resource "aws_sqs_queue" "ocr_results_dlq" {
  name                      = "${var.project}-ocr-results-dlq"
  message_retention_seconds = 1209600 # 14 days
}

resource "aws_sqs_queue" "ocr_results" {
  name = "${var.project}-ocr-results"

  # The stand may be down while the Lambda still sends results: keep them as long as SQS allows
  message_retention_seconds  = 1209600
  visibility_timeout_seconds = 60 # saving a result takes milliseconds

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.ocr_results_dlq.arn
    maxReceiveCount     = 10 # about 10 minutes: survives a short database outage
  })
}
