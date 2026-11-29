import json
import logging

logger = logging.getLogger()
logger.setLevel(logging.INFO)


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
            key = s3_record["s3"]["object"]["key"]
            size = s3_record["s3"]["object"].get("size")
            logger.info(
                json.dumps(
                    {"msg": "file received", "bucket": bucket, "key": key, "size": size}
                )
            )

    return {"processed": len(event["Records"])}
