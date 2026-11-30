import json
import logging
import posixpath
from datetime import datetime, timezone
from urllib.parse import unquote_plus

import boto3

from extractors import EXTRACTORS, ExtractionError, extract_text

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")

SOURCE_PREFIX = "ocr-uploads/"
RESULT_PREFIX = "ocr-results/"
STATUS_PREFIX = "ocr-status/"
# Raise it when processing changes (for example, OCR is added): files are then processed again
PIPELINE_VERSION = 1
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


def status_key_for(key):
    return STATUS_PREFIX + key.removeprefix(SOURCE_PREFIX) + ".json"


def process_file(bucket, key, size, event_etag):
    extension = posixpath.splitext(key)[1].lower()
    if extension not in EXTRACTORS or size > MAX_BYTES:
        reason = "unsupported format" if extension not in EXTRACTORS else "file is too large"
        save_status(bucket, key, "skipped", event_etag, reason=reason)
        return

    response = s3.get_object(Bucket=bucket, Key=key)
    etag = response["ETag"].strip('"')  # changes when the content changes

    previous = find_status(bucket, status_key_for(key))
    if previous and previous["etag"] == etag and previous["version"] == PIPELINE_VERSION:
        logger.info(json.dumps({"msg": "already processed", "key": key, "status": previous["status"]}, ensure_ascii=False))
        return

    data = response["Body"].read()

    try:
        text = extract_text(extension, data)
    except ExtractionError as error:
        # Permanent error: don't raise, otherwise SQS would retry a file that can't be read
        save_status(bucket, key, "failed", etag, reason=str(error)[:300])
        return

    if not text:
        save_status(bucket, key, "needs_ocr" if extension == ".pdf" else "no_text", etag)
        return

    result_key = RESULT_PREFIX + key.removeprefix(SOURCE_PREFIX) + ".extracted.txt"
    s3.put_object(
        Bucket=bucket,
        Key=result_key,
        Body=text.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
    )
    # The status is written last: if anything above fails, the retry does the work again
    save_status(bucket, key, "done", etag, result_key=result_key, chars=len(text))


def handler(event, context):
    """Entry point: Lambda calls this with a batch of SQS messages."""
    for record in event["Records"]:
        s3_event = json.loads(record["body"])

        # S3 sends a test event once when the notification is configured
        if s3_event.get("Event") == "s3:TestEvent":
            logger.info("Skipping S3 test event")
            continue

        for s3_record in s3_event.get("Records", []):
            bucket = s3_record["s3"]["bucket"]["name"]
            key = unquote_plus(s3_record["s3"]["object"]["key"])
            size = s3_record["s3"]["object"].get("size", 0)
            process_file(bucket, key, size, s3_record["s3"]["object"].get("eTag", ""))

    return {"processed": len(event["Records"])}
