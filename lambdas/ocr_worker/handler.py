import json
import logging
import os
import posixpath
from datetime import datetime, timezone
from urllib.parse import unquote_plus

import boto3

from extractors import EXTRACTORS, ExtractionError, extract_sections, join_sections

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")
sqs = boto3.client("sqs")

SOURCE_PREFIX = "ocr-uploads/"
RESULT_PREFIX = "ocr-results/"
STATUS_PREFIX = "ocr-status/"
# Raise it when processing changes (for example, OCR is added): files are then processed again
PIPELINE_VERSION = 2
# Format of the .extracted.json file: the input for chunking
SECTIONS_VERSION = 1
# Version of the messages shared with the backend (app/schemas/document_messages.py)
MESSAGE_VERSION = 1
MAX_BYTES = 5 * 1024 * 1024


def find_status(bucket, status_key):
    # list first: without full ListBucket rights, get_object on a missing key says AccessDenied
    listing = s3.list_objects_v2(Bucket=bucket, Prefix=status_key, MaxKeys=1)
    if not any(item["Key"] == status_key for item in listing.get("Contents", [])):
        return None
    return json.loads(s3.get_object(Bucket=bucket, Key=status_key)["Body"].read())


def save_status(bucket, key, status, etag, **details):
    body = {"status": status, "source_key": key, "etag": etag, "version": PIPELINE_VERSION, **details}
    body["updated_at"] = datetime.now(timezone.utc).isoformat()
    s3.put_object(
        Bucket=bucket,
        Key=status_key_for(key),
        Body=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )
    level = logging.INFO if status == "done" else logging.ERROR if status == "failed" else logging.WARNING
    logger.log(level, json.dumps({"msg": "file " + status, "key": key, **details}, ensure_ascii=False))
    return body


def status_key_for(key):
    return STATUS_PREFIX + key.removeprefix(SOURCE_PREFIX) + ".json"


def process_file(bucket, key, size=None, event_etag=""):
    """Processes one file and returns its status. Safe to call again for the same content."""
    extension = posixpath.splitext(key)[1].lower()
    if extension not in EXTRACTORS:
        return save_status(bucket, key, "skipped", event_etag, reason="unsupported format")
    if size is not None and size > MAX_BYTES:
        return save_status(bucket, key, "skipped", event_etag, reason="file is too large")

    response = s3.get_object(Bucket=bucket, Key=key)
    etag = response["ETag"].strip('"')  # changes when the content changes

    previous = find_status(bucket, status_key_for(key))
    if previous and previous["etag"] == etag and previous["version"] == PIPELINE_VERSION:
        logger.info(json.dumps({"msg": "already processed", "key": key, "status": previous["status"]}, ensure_ascii=False))
        return previous

    # A backend job has no size: check it before the body is downloaded
    if response["ContentLength"] > MAX_BYTES:
        return save_status(bucket, key, "skipped", etag, reason="file is too large")
    data = response["Body"].read()

    try:
        sections = extract_sections(extension, data)
    except ExtractionError as error:
        # Permanent error: don't raise, otherwise SQS would retry a file that can't be read
        return save_status(bucket, key, "failed", etag, reason=str(error)[:300])

    text = join_sections(extension, sections)
    if not text:
        return save_status(bucket, key, "needs_ocr" if extension == ".pdf" else "no_text", etag)

    base_key = RESULT_PREFIX + key.removeprefix(SOURCE_PREFIX) + ".extracted"
    document = {
        "version": SECTIONS_VERSION,
        "source_key": key,
        "etag": etag,
        "format": extension.removeprefix("."),
        "sections": sections,
    }
    s3.put_object(
        Bucket=bucket,
        Key=base_key + ".json",
        Body=json.dumps(document, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )
    result_key = base_key + ".txt"
    s3.put_object(
        Bucket=bucket,
        Key=result_key,
        Body=text.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
    )
    # The status is written last: if anything above fails, the retry does the work again
    return save_status(
        bucket, key, "done", etag, result_key=result_key, sections_key=base_key + ".json", chars=len(text)
    )


def process_job(job):
    """A job from the backend: process the material and report the result back."""
    if job["version"] != MESSAGE_VERSION:
        raise ValueError(f"unsupported job version: {job['version']}")

    status = process_file(job["bucket"], job["key"])
    result = {
        "type": "material.processed",
        "version": MESSAGE_VERSION,
        "material_id": job["material_id"],
        "key": job["key"],
        "status": status["status"],
        "text_key": status.get("result_key"),
        "reason": status.get("reason"),
    }
    # Sent even when the file was "already processed": the previous attempt may have failed right here.
    # If sending fails, the exception makes SQS deliver the job again.
    sqs.send_message(QueueUrl=os.environ["RESULTS_QUEUE_URL"], MessageBody=json.dumps(result, ensure_ascii=False))


def handler(event, context):
    """Entry point: Lambda calls this with a batch of SQS messages."""
    for record in event["Records"]:
        message = json.loads(record["body"])

        # S3 sends a test event once when the notification is configured
        if message.get("Event") == "s3:TestEvent":
            logger.info("Skipping S3 test event")
            continue

        if message.get("type") == "material.process":
            process_job(message)
            continue

        if "Records" not in message:
            # raising keeps the message: after 3 attempts it is in the DLQ instead of silently disappearing
            raise ValueError("unknown message format")

        # S3 notification (manual uploads under ocr-uploads/)
        for s3_record in message["Records"]:
            bucket = s3_record["s3"]["bucket"]["name"]
            key = unquote_plus(s3_record["s3"]["object"]["key"])
            size = s3_record["s3"]["object"].get("size", 0)
            process_file(bucket, key, size, s3_record["s3"]["object"].get("eTag", ""))

    return {"processed": len(event["Records"])}
