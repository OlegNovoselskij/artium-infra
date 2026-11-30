import json
import logging
import posixpath
from urllib.parse import unquote_plus

import boto3

from extractors import EXTRACTORS, ExtractionError, extract_text

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3 = boto3.client("s3")

SOURCE_PREFIX = "ocr-uploads/"
RESULT_PREFIX = "ocr-results/"
MAX_BYTES = 5 * 1024 * 1024


def process_file(bucket, key, size):
    extension = posixpath.splitext(key)[1].lower()
    if extension not in EXTRACTORS or size > MAX_BYTES:
        logger.warning(json.dumps({"msg": "file skipped", "key": key, "size": size}))
        return

    response = s3.get_object(Bucket=bucket, Key=key)
    data = response["Body"].read()

    try:
        text = extract_text(extension, data)
    except ExtractionError as error:
        # Permanent error: don't raise, otherwise SQS would retry a file that can't be read
        logger.error(json.dumps({"msg": "file failed", "key": key, "error": str(error)}))
        return

    if not text:
        reason = "needs ocr" if extension == ".pdf" else "no text"
        logger.warning(json.dumps({"msg": reason, "key": key}))
        return

    result_key = RESULT_PREFIX + key.removeprefix(SOURCE_PREFIX) + ".extracted.txt"
    s3.put_object(
        Bucket=bucket,
        Key=result_key,
        Body=text.encode("utf-8"),
        ContentType="text/plain; charset=utf-8",
    )
    logger.info(json.dumps({"msg": "file processed", "key": key, "result_key": result_key, "chars": len(text)}))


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
            process_file(bucket, key, size)

    return {"processed": len(event["Records"])}
