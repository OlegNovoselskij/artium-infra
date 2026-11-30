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

# Allow S3 (only our private bucket) to send messages to the queue
resource "aws_sqs_queue_policy" "ocr" {
  queue_url = aws_sqs_queue.ocr.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.ocr.arn
      Condition = {
        ArnEquals = { "aws:SourceArn" = aws_s3_bucket.files["private"].arn }
      }
    }]
  })
}

# New object under ocr-uploads/ -> message to the queue
resource "aws_s3_bucket_notification" "private" {
  bucket = aws_s3_bucket.files["private"].id

  queue {
    queue_arn     = aws_sqs_queue.ocr.arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "ocr-uploads/"
  }

  # S3 checks it can write to the queue when the notification is created
  depends_on = [aws_sqs_queue_policy.ocr]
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
