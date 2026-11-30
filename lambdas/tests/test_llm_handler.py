"""The Lambda handler with fake AWS clients and a fake model: no network, no keys."""

import hashlib
import io
import json
import logging
import re
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parents[1]))

from llm_worker import handler  # noqa: E402
from llm_worker.llm import LLMConfigError, LLMResponse, LLMResponseError, LLMUnavailableError  # noqa: E402

LECTURE = "Секретний текст лекції: індекс прискорює пошук, але сповільнює запис. " * 3
TEXT_KEY = "ocr-results/courses/1/lessons/2/material/a.pdf.extracted.txt"
REQUEST_ID = "0123456789abcdef0123456789abcdef"
PACK = {
    "summary": "Секретний конспект.",
    "topics": ["Індекси"],
    "terms": [],
    "questions": [{"text": "Чому?", "question_type": "open_text", "options": [], "explanation": "Тому."}],
}


class AwsError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeAWS:
    """S3, SQS and Secrets Manager in one object."""

    def __init__(self):
        self.objects = {TEXT_KEY: LECTURE.encode()}
        self.sent, self.delays, self.secret_reads = [], [], 0
        self.secret = "test-secret-key"
        self.fail_send = self.fail_delay = False
        self.rival = None  # an outcome another copy of the job saves just before ours

    def get_object(self, Bucket, Key):
        data = self.objects[Key]
        return {"Body": io.BytesIO(data), "ETag": f'"{hashlib.md5(data).hexdigest()}"'}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        keys = sorted(key for key in self.objects if key.startswith(Prefix))[:MaxKeys]
        return {"Contents": [{"Key": key} for key in keys]} if keys else {}

    def put_object(self, Bucket, Key, Body, ContentType, IfNoneMatch):
        assert IfNoneMatch == "*"
        if self.rival:
            self.objects[Key] = json.dumps(self.rival).encode()
        if Key in self.objects:
            raise AwsError("PreconditionFailed")
        self.objects[Key] = Body

    def send_message(self, QueueUrl, MessageBody):
        if self.fail_send:
            raise ConnectionError("SQS is unavailable")
        self.sent.append((QueueUrl, json.loads(MessageBody)))

    def change_message_visibility(self, QueueUrl, ReceiptHandle, VisibilityTimeout):
        if self.fail_delay:
            raise AwsError("AccessDenied")
        self.delays.append((QueueUrl, ReceiptHandle, VisibilityTimeout))

    def get_secret_value(self, SecretId):
        self.secret_reads += 1
        return {"SecretString": self.secret}

    def results(self):
        return {k: json.loads(v) for k, v in self.objects.items() if k.startswith("llm-results/")}


class FakeLLM:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers) or [json.dumps(PACK)], 0

    def complete_json(self, **request):
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(answer, "fake-model-1", 100, 20)


@pytest.fixture
def aws(monkeypatch):
    fake = FakeAWS()
    clients = {"s3": fake, "sqs": fake, "secretsmanager": fake}
    monkeypatch.setattr(handler, "_clients", clients)
    for name, value in {
        "FILES_BUCKET": "files", "RESULTS_QUEUE_URL": "results-url", "JOBS_QUEUE_URL": "jobs-url",
        "OPENAI_SECRET_ARN": "secret-arn", "LLM_MODEL": "test-model", "LLM_REASONING_EFFORT": "low",
    }.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    return fake


def use(llm):
    handler._clients["llm"] = llm
    return llm


def event(receive_count=1, body=None, **changes):
    job = {
        "type": "material.generate", "version": 2, "request_id": REQUEST_ID, "material_id": 7,
        "bucket": "files", "text_key": TEXT_KEY,
    }  # fmt: skip
    return {
        "Records": [
            {
                "body": json.dumps({**job, **changes}) if body is None else body,
                "receiptHandle": "handle",
                "attributes": {"ApproximateReceiveCount": str(receive_count)},
            }
        ]
    }


def test_a_job_saves_the_material_and_reports_it(aws, caplog):
    use(FakeLLM())
    with caplog.at_level(logging.INFO):
        handler.handler(event(), None)
    [(key, saved)] = aws.results().items()
    etag = hashlib.md5(LECTURE.encode()).hexdigest()
    name = f"{etag}-p{handler.PROMPT_VERSION}-test-model-low-{REQUEST_ID}.json"
    assert key == f"llm-results/courses/1/lessons/2/material/a.pdf.extracted.txt/{name}"
    assert saved["status"] == "done" and saved["pack"] == PACK and saved["text_etag"] == etag
    assert saved["usage"] == {"input_tokens": 100, "output_tokens": 20, "attempts": 1}
    [(queue, message)] = aws.sent
    assert queue == "results-url" and message["type"] == "material.generated"
    assert (message["material_id"], message["status"], message["result_key"]) == (7, "done", key)
    assert (message["version"], message["request_id"]) == (2, REQUEST_ID)
    assert "pack" not in message
    assert '"input_tokens": 100' in caplog.text
    assert "Секретний" not in caplog.text


def test_the_same_job_again_costs_nothing_and_reports_again(aws):
    llm = use(FakeLLM())
    handler.handler(event(), None)
    handler.handler(event(), None)
    assert llm.calls == 1 and len(aws.results()) == 1
    assert aws.sent[0] == aws.sent[1]


def test_a_new_request_for_the_same_text_is_generated_again(aws):
    llm = use(FakeLLM())
    handler.handler(event(), None)
    handler.handler(event(request_id="f" * 32), None)
    assert llm.calls == 2 and len(aws.results()) == 2
    assert [message["request_id"] for _, message in aws.sent] == [REQUEST_ID, "f" * 32]


@pytest.mark.parametrize("change", ["text", "prompt", "model", "effort"])
def test_a_new_text_prompt_model_or_effort_is_generated_again(aws, monkeypatch, change):
    llm = use(FakeLLM())
    handler.handler(event(), None)
    if change == "text":
        aws.objects[TEXT_KEY] = (LECTURE + "Доповнення.").encode()
    elif change == "prompt":
        monkeypatch.setattr(handler, "PROMPT_VERSION", 999)
    else:
        monkeypatch.setenv("LLM_MODEL" if change == "model" else "LLM_REASONING_EFFORT", "other")
    handler.handler(event(), None)
    assert llm.calls == 2 and len(aws.results()) == 2


def test_if_sending_fails_the_retry_sends_without_a_new_model_call(aws):
    llm = use(FakeLLM())
    aws.fail_send = True
    with pytest.raises(ConnectionError):
        handler.handler(event(), None)
    aws.fail_send = False
    handler.handler(event(receive_count=2), None)
    assert llm.calls == 1 and len(aws.sent) == 1


def test_the_first_saved_outcome_wins_a_race(aws):
    use(FakeLLM())
    aws.rival = {"status": "failed", "reason": "saved by the other copy", "prompt_version": 2, "model": "test-model"}
    handler.handler(event(), None)
    assert aws.sent[0][1]["reason"] == "saved by the other copy"


def test_another_s3_error_is_not_hidden(aws, monkeypatch):
    use(FakeLLM())

    def denied(**request):
        raise AwsError("AccessDenied")

    monkeypatch.setattr(aws, "put_object", denied)
    with pytest.raises(AwsError):
        handler.handler(event(), None)
    assert not aws.sent


@pytest.mark.parametrize(
    ("data", "answers", "reason"),
    [
        (b"short", (), "too short"),
        (b"\xff\xfe\x00" * 100, (), "not UTF-8"),
        (LECTURE.encode(), (LLMResponseError("truncated"),), "unusable answer: truncated"),
        (LECTURE.encode(), (LLMResponseError("refused"),), "unusable answer: refused"),
        (LECTURE.encode(), ("not json",), "unusable answer: invalid"),
    ],
)
def test_a_permanent_failure_is_saved_and_reported_without_a_retry(aws, data, answers, reason):
    llm = use(FakeLLM(*answers))
    aws.objects[TEXT_KEY] = data
    handler.handler(event(), None)
    handler.handler(event(), None)
    assert aws.sent[0][1]["status"] == "failed" and reason in aws.sent[0][1]["reason"]
    assert llm.calls <= 2  # nothing is paid for the second delivery
    assert not aws.delays


@pytest.mark.parametrize(
    ("error", "receive_count", "delay"),
    [
        (LLMUnavailableError("OpenAI: rate limit"), 1, 30),
        (LLMConfigError("OpenAI: no quota left"), 3, 300),
        (LLMResponseError("failed"), 9, 600),
    ],
)
def test_a_temporary_or_config_problem_keeps_the_job(aws, error, receive_count, delay):
    use(FakeLLM(error))
    with pytest.raises(handler.RetryableError):
        handler.handler(event(receive_count=receive_count), None)
    assert not aws.results() and not aws.sent
    assert aws.delays == [("jobs-url", "handle", delay)]


def test_a_failed_delay_change_does_not_hide_the_real_error(aws):
    use(FakeLLM(LLMUnavailableError("down")))
    aws.fail_delay = True
    with pytest.raises(handler.RetryableError):
        handler.handler(event(), None)


def test_the_traceback_does_not_carry_the_original_provider_message(aws):
    import traceback

    class Failing:
        def complete_json(self, **request):
            try:
                raise RuntimeError("Incorrect API key provided: sk-secret-part")
            except RuntimeError as original:
                raise LLMConfigError("OpenAI: HTTP 401") from original

    use(Failing())
    with pytest.raises(handler.RetryableError) as caught:
        handler.handler(event(), None)
    assert "sk-secret-part" not in "".join(traceback.format_exception(caught.value))
    assert "llm" not in handler._clients  # the secret is read again next time


def test_the_key_comes_from_the_secret_once(aws, monkeypatch):
    created = []

    def factory(key, model, **options):
        created.append((key, model, options))
        return FakeLLM()

    monkeypatch.setattr(handler, "OpenAIClient", factory)
    aws.secret = "  test-secret-key\n"
    handler.handler(event(), None)
    aws.objects[TEXT_KEY] = (LECTURE + "Нове.").encode()
    handler.handler(event(), None)
    assert created == [("test-secret-key", "test-model", {"reasoning_effort": "low"})] and aws.secret_reads == 1


@pytest.mark.parametrize("secret", ["", '{"OPENAI_API_KEY": "x"}'])
def test_a_wrong_secret_format_is_a_config_problem(aws, secret):
    aws.secret = secret
    with pytest.raises(handler.RetryableError, match="plain text"):
        handler.handler(event(), None)


def test_an_unreadable_secret_or_an_aws_error_is_retried_soon(aws, monkeypatch):
    def missing(SecretId):
        raise AwsError("ResourceNotFoundException")

    monkeypatch.setattr(aws, "get_secret_value", missing)
    with pytest.raises(handler.RetryableError, match="cannot read the secret"):
        handler.handler(event(), None)
    use(FakeLLM())
    aws.fail_send = True
    with pytest.raises(ConnectionError):
        handler.handler(event(receive_count=2), None)
    assert [delay for *_, delay in aws.delays] == [30, 120]


@pytest.mark.parametrize(
    "bad",
    [
        {"body": "not json"},
        {"body": "{}"},
        {"version": 1},
        {"request_id": None},
        {"request_id": "../../secrets"},
        {"type": "material.process"},
        {"material_id": "7"},
        {"material_id": 0},
        {"text_key": "courses/1/lessons/2/material/a.pdf"},
        {"extra": 1},
    ],
)
def test_a_wrong_message_raises_and_calls_nothing(aws, bad):
    llm = use(FakeLLM())
    with pytest.raises((ValueError, ValidationError)):
        handler.handler(event(**bad), None)
    assert llm.calls == 0 and not aws.sent


def test_another_bucket_is_refused(aws):
    llm = use(FakeLLM())
    with pytest.raises(ValueError, match="unknown bucket"):
        handler.handler(event(bucket="someone-else"), None)
    assert llm.calls == 0


def test_the_image_contains_every_module_the_handler_imports():
    folder = Path(__file__).parents[1] / "llm_worker"
    copied = re.search(r"^COPY (__init__\.py .*) \S+$", (folder / "Dockerfile").read_text(), re.M).group(1).split()
    needed, queue = {"__init__.py"}, ["handler.py"]
    while queue:
        name = queue.pop()
        if name not in needed:
            needed.add(name)
            queue += [f"{m}.py" for m in re.findall(r"^from \.(\w+) import", (folder / name).read_text(), re.M)]
    assert needed == set(copied)
