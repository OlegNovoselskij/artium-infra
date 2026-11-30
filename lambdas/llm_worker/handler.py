"""AWS Lambda: a job from SQS -> study material in S3 -> a result message to the backend.

This module only connects AWS with the generator: what to generate is decided in generator.py.

Outcomes of a job:
- done or failed (the text or the answer is unusable): the outcome is saved to S3, reported, and the
  message is deleted. The same job delivered again gets the saved outcome and costs nothing.
- a temporary or a configuration problem: an exception. SQS delivers the job again, and after
  several attempts moves it to the dead-letter queue.

Nothing here logs the lecture, the answer of the model or the key.
"""

import json
import logging
import os
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .generator import InputError, generate_study_pack
from .llm import LLMConfigError, LLMError, LLMResponseError, LLMUnavailableError
from .openai_client import OpenAIClient
from .prompt import PROMPT_VERSION

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Version of the messages shared with the backend (app/schemas/generation_messages.py)
MESSAGE_VERSION = 2
TEXT_PREFIX = "ocr-results/"  # written by the text extraction Lambda
RESULT_PREFIX = "llm-results/"
# How long a failed job stays hidden before the next attempt, by the number of the attempt.
# Without this it would wait for the whole visibility timeout of the queue (42 minutes).
RETRY_DELAYS = (30, 120, 300, 600, 600)


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    type: Literal["material.generate"]
    version: Literal[2]
    # one per request of a teacher: a redelivery keeps it, "generate again" gets a new one
    request_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    material_id: int = Field(gt=0)
    bucket: str = Field(min_length=1)
    text_key: str = Field(pattern=rf"^{TEXT_PREFIX}.+\.txt$")


class RetryableError(RuntimeError):
    """The job must be delivered again."""


_clients: dict = {}


def _aws(service: str):
    if service not in _clients:
        import boto3  # included in the AWS base image; imported here so that tests don't need it

        _clients[service] = boto3.client(service)
    return _clients[service]


def _llm():
    """One client per running Lambda instance: the secret is not read for every job."""
    if "llm" not in _clients:
        try:
            secret = _aws("secretsmanager").get_secret_value(SecretId=os.environ["OPENAI_SECRET_ARN"])
        except Exception as error:  # no value yet, no access
            raise LLMConfigError(f"cannot read the secret: {type(error).__name__}") from None
        key = secret["SecretString"].strip()
        if not key or key.startswith("{"):
            raise LLMConfigError("the secret must contain only the API key as plain text")
        _clients["llm"] = OpenAIClient(
            key, os.environ["LLM_MODEL"], reasoning_effort=os.environ.get("LLM_REASONING_EFFORT") or None
        )
    return _clients["llm"]


def result_key_for(text_key: str, etag: str, request_id: str) -> str:
    """A repeated delivery of one request gives the same key: this is what makes it free.

    A new request gets a new key, so a teacher who rejected a draft gets another one, not the same
    one from S3. The key ends with the request id: the backend checks it before reading the object.
    """
    effort = os.environ.get("LLM_REASONING_EFFORT") or "default"
    name = f"{etag}-p{PROMPT_VERSION}-{os.environ['LLM_MODEL']}-{effort}-{request_id}.json"
    return f"{RESULT_PREFIX}{text_key.removeprefix(TEXT_PREFIX)}/{name}"


def _find_result(bucket: str, key: str) -> dict | None:
    s3 = _aws("s3")
    # list first: without full ListBucket rights, get_object on a missing key says AccessDenied
    listing = s3.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1)
    if not any(item["Key"] == key for item in listing.get("Contents", [])):
        return None
    return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())


def _save_result(bucket: str, key: str, outcome: dict) -> dict:
    """Writes the outcome once. If another copy of the job was faster, its outcome wins."""
    try:
        _aws("s3").put_object(
            Bucket=bucket,
            Key=key,
            Body=json.dumps(outcome, ensure_ascii=False).encode("utf-8"),
            ContentType="application/json",
            IfNoneMatch="*",  # only if there is no such object yet
        )
    except Exception as error:
        code = getattr(error, "response", {}).get("Error", {}).get("Code")
        if code != "PreconditionFailed":
            raise
        return _find_result(bucket, key)
    return outcome


def _generate(text: str, material_id: int) -> dict:
    """Returns the outcome to save, or raises RetryableError."""
    try:
        result = generate_study_pack(text, _llm())
    except InputError as error:
        return {"status": "failed", "reason": str(error)}
    except LLMResponseError as error:
        _log(
            logging.WARNING, "unusable answer", material_id=material_id, reason=error.reason,
            input_tokens=error.input_tokens, output_tokens=error.output_tokens,
        )  # fmt: skip
        if error.reason == "failed":  # the provider could not finish: not a property of this text
            raise RetryableError("the provider could not complete the response") from None
        return {"status": "failed", "reason": f"unusable answer: {error.reason}"}
    except LLMError as error:
        if isinstance(error, LLMConfigError):
            _clients.pop("llm", None)  # the next attempt reads the secret again: it may be fixed by then
        elif not isinstance(error, LLMUnavailableError):
            raise
        # "from None": a traceback with the original exception could put its message into the logs,
        # and an authentication error of the provider quotes a part of the key
        raise RetryableError(f"{type(error).__name__}: {error}") from None

    return {
        "status": "done",
        "pack": result.pack.model_dump(),
        "usage": {
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
            "attempts": result.attempts,
        },
        "response_model": result.model,
    }


def process_job(job: Job) -> None:
    if job.bucket != os.environ["FILES_BUCKET"]:
        raise ValueError("the job points to an unknown bucket")

    response = _aws("s3").get_object(Bucket=job.bucket, Key=job.text_key)
    etag = response["ETag"].strip('"')  # changes when the text changes
    key = result_key_for(job.text_key, etag, job.request_id)

    outcome = _find_result(job.bucket, key)
    if outcome:
        _log(logging.INFO, "already generated", material_id=job.material_id, status=outcome["status"])
    else:
        try:
            text = response["Body"].read().decode("utf-8")
        except UnicodeDecodeError:
            outcome = {"status": "failed", "reason": "the text is not UTF-8"}
        else:
            outcome = _generate(text, job.material_id)
        outcome |= {
            "text_key": job.text_key,
            "text_etag": etag,
            "prompt_version": PROMPT_VERSION,
            "model": os.environ["LLM_MODEL"],
            "reasoning_effort": os.environ.get("LLM_REASONING_EFFORT") or None,
            "created_at": datetime.now(UTC).isoformat(),
        }
        outcome = _save_result(job.bucket, key, outcome)
        level = logging.INFO if outcome["status"] == "done" else logging.WARNING
        _log(
            level, "material " + outcome["status"], material_id=job.material_id,
            reason=outcome.get("reason"), **outcome.get("usage", {}),
        )  # fmt: skip

    message = {
        "type": "material.generated",
        "version": MESSAGE_VERSION,
        "request_id": job.request_id,
        "material_id": job.material_id,
        "text_key": job.text_key,
        "text_etag": etag,
        "status": outcome["status"],
        "result_key": key,  # the material itself stays in S3: it may be larger than a message should be
        "reason": outcome.get("reason"),
        "prompt_version": outcome["prompt_version"],
        "model": outcome["model"],
    }
    # Sent for a saved outcome too: the previous attempt may have failed right here
    _aws("sqs").send_message(
        QueueUrl=os.environ["RESULTS_QUEUE_URL"], MessageBody=json.dumps(message, ensure_ascii=False)
    )


def _log(level: int, message: str, **fields) -> None:
    logger.log(level, json.dumps({"msg": message, **fields}, ensure_ascii=False))


def _delay_next_attempt(record: dict) -> None:
    attempt = int(record["attributes"]["ApproximateReceiveCount"])
    try:
        _aws("sqs").change_message_visibility(
            QueueUrl=os.environ["JOBS_QUEUE_URL"],
            ReceiptHandle=record["receiptHandle"],
            VisibilityTimeout=RETRY_DELAYS[min(attempt, len(RETRY_DELAYS)) - 1],
        )
    except Exception as error:  # only a speed-up: without it the job comes back later
        _log(logging.WARNING, "could not shorten the retry delay", error=type(error).__name__)


def handler(event, context):
    """Entry point. The queue delivers one message at a time (batch size 1)."""
    for record in event["Records"]:
        # an unreadable message raises too: it ends up in the DLQ instead of silently disappearing
        job = Job.model_validate(json.loads(record["body"]))
        try:
            process_job(job)
        except Exception as error:
            # the text of our own error is safe to log, of any other one only the type
            reason = str(error) if isinstance(error, RetryableError) else type(error).__name__
            _log(logging.ERROR, "job will be retried", material_id=job.material_id, error=reason)
            _delay_next_attempt(record)
            raise
    return {"processed": len(event["Records"])}
