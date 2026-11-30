import hashlib
import io
import json
import sys
import types
from pathlib import Path
from urllib.parse import quote_plus

import pytest
from docx import Document
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).parents[1] / "ocr_worker"))
# The tests never talk to AWS: boto3 is replaced before the handler is imported
sys.modules["boto3"] = types.SimpleNamespace(client=lambda name: None)

import handler  # noqa: E402
from extractors import ExtractionError, extract_text  # noqa: E402


class FakeS3:
    def __init__(self):
        self.objects = {}

        self.writes = []
        self.fail_on = None

    def get_object(self, Bucket, Key):
        data = self.objects[Key]
        return {"Body": io.BytesIO(data), "ETag": f'"{hashlib.md5(data).hexdigest()}"', "ContentLength": len(data)}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys):
        keys = sorted(key for key in self.objects if key.startswith(Prefix))[:MaxKeys]
        return {"Contents": [{"Key": key} for key in keys]} if keys else {}

    def put_object(self, Bucket, Key, Body, ContentType):
        if self.fail_on and Key.startswith(self.fail_on):
            raise ConnectionError("S3 is unavailable")
        self.writes.append(Key)
        self.objects[Key] = Body


def read_status(s3, name):
    return json.loads(s3.objects[f"ocr-status/{name}.json"])


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(handler, "s3", fake)
    return fake


def run(key, size=10):
    s3_event = {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": quote_plus(key, safe="/"), "size": size}}}]}
    return handler.handler({"Records": [{"body": json.dumps(s3_event)}]}, None)


def make_docx():
    document = Document()
    document.add_paragraph("Лекція перша")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "SQS"
    table.rows[0].cells[1].text = "черга"
    document.add_paragraph("Кінець")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def make_pdf(text):
    """Smallest PDF with one page. An empty text gives a page without a text layer, like a scan."""
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode() if text else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(pdf)


def test_txt_with_bom():
    assert extract_text(".txt", "﻿Привіт\r\n".encode()) == "Привіт"


def test_docx_keeps_paragraphs_and_tables_in_order():
    assert extract_text(".docx", make_docx()) == "Лекція перша\nSQS | черга\nКінець"


def test_pdf_text_layer():
    assert extract_text(".pdf", make_pdf("Hello lecture")) == "Hello lecture"


def test_pdf_without_text_layer_is_empty():
    buffer = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(buffer)
    assert extract_text(".pdf", buffer.getvalue()) == ""


@pytest.mark.parametrize("extension", [".pdf", ".docx", ".txt"])
def test_broken_file(extension):
    with pytest.raises(ExtractionError):
        extract_text(extension, b"\xff\xfe\x00 broken")


def test_result_is_saved_once_for_a_repeated_message(s3):
    s3.objects["ocr-uploads/моя лекція.DOCX"] = make_docx()
    run("ocr-uploads/моя лекція.DOCX")
    run("ocr-uploads/моя лекція.DOCX")
    assert s3.writes == ["ocr-results/моя лекція.DOCX.extracted.txt", "ocr-status/моя лекція.DOCX.json"]
    assert read_status(s3, "моя лекція.DOCX")["status"] == "done"


def test_changed_content_is_processed_again(s3):
    s3.objects["ocr-uploads/a.txt"] = b"first"
    run("ocr-uploads/a.txt")
    s3.objects["ocr-uploads/a.txt"] = b"second"
    run("ocr-uploads/a.txt")
    assert s3.objects["ocr-results/a.txt.extracted.txt"] == b"second"
    assert len(s3.writes) == 4


def test_new_pipeline_version_processes_again(s3, monkeypatch):
    s3.objects["ocr-uploads/scan.pdf"] = make_pdf("")
    run("ocr-uploads/scan.pdf")
    monkeypatch.setattr(handler, "PIPELINE_VERSION", handler.PIPELINE_VERSION + 1)
    run("ocr-uploads/scan.pdf")
    assert len(s3.writes) == 2


@pytest.mark.parametrize("prefix", ["ocr-results/", "ocr-status/"])
def test_retry_after_failed_write_finishes_the_work(s3, prefix):
    s3.objects["ocr-uploads/a.txt"] = b"text"
    s3.fail_on = prefix
    with pytest.raises(ConnectionError):
        run("ocr-uploads/a.txt")
    s3.fail_on = None
    run("ocr-uploads/a.txt")
    assert read_status(s3, "a.txt")["status"] == "done"


@pytest.mark.parametrize(
    ("key", "data", "status"),
    [
        ("ocr-uploads/scan.pdf", make_pdf(""), "needs_ocr"),
        ("ocr-uploads/empty.txt", b"  \n", "no_text"),
        ("ocr-uploads/broken.pdf", b"not a pdf", "failed"),
    ],
)
def test_no_result_and_no_retry(s3, key, data, status):
    s3.objects[key] = data
    assert run(key) == {"processed": 1}  # no exception: SQS deletes the message
    name = key.removeprefix("ocr-uploads/")
    assert s3.writes == [f"ocr-status/{name}.json"]
    assert read_status(s3, name)["status"] == status


@pytest.mark.parametrize(("key", "size"), [("ocr-uploads/a.png", 10), ("ocr-uploads/big.pdf", 6 * 1024 * 1024)])
def test_skipped_files_are_not_downloaded(s3, key, size):
    run(key, size)  # FakeS3 is empty: a download would raise KeyError
    assert read_status(s3, key.removeprefix("ocr-uploads/"))["status"] == "skipped"


def test_s3_failure_is_raised_so_sqs_retries(s3):
    with pytest.raises(KeyError):
        run("ocr-uploads/missing.txt")


def test_s3_test_event_is_ignored(s3):
    handler.handler({"Records": [{"body": json.dumps({"Event": "s3:TestEvent"})}]}, None)
    assert s3.objects == {}


class FakeSQS:
    def __init__(self):
        self.sent = []
        self.error = None

    def send_message(self, QueueUrl, MessageBody):
        if self.error:
            raise self.error
        self.sent.append((QueueUrl, json.loads(MessageBody)))


@pytest.fixture
def sqs(monkeypatch):
    fake = FakeSQS()
    monkeypatch.setattr(handler, "sqs", fake)
    monkeypatch.setenv("RESULTS_QUEUE_URL", "https://sqs.test/results")
    return fake


MATERIAL_KEY = "courses/1/lessons/2/material/abc.txt"


def run_job(key=MATERIAL_KEY, version=1):
    job = {"type": "material.process", "version": version, "material_id": 7, "bucket": "b", "key": key}
    return handler.handler({"Records": [{"body": json.dumps(job)}]}, None)


def test_job_result_is_sent_back(s3, sqs):
    s3.objects[MATERIAL_KEY] = b"text"
    run_job()
    assert sqs.sent == [
        (
            "https://sqs.test/results",
            {
                "type": "material.processed",
                "version": 1,
                "material_id": 7,
                "key": MATERIAL_KEY,
                "status": "done",
                "text_key": f"ocr-results/{MATERIAL_KEY}.extracted.txt",
                "reason": None,
            },
        )
    ]
    assert s3.objects[f"ocr-results/{MATERIAL_KEY}.extracted.txt"] == b"text"


def test_result_lost_while_sending_is_sent_again_without_reprocessing(s3, sqs):
    s3.objects[MATERIAL_KEY] = b"text"
    sqs.error = ConnectionError("SQS is unavailable")
    with pytest.raises(ConnectionError):
        run_job()
    sqs.error = None
    writes = list(s3.writes)
    run_job()
    assert s3.writes == writes
    assert sqs.sent[0][1]["status"] == "done"
    assert sqs.sent[0][1]["text_key"] == f"ocr-results/{MATERIAL_KEY}.extracted.txt"


@pytest.mark.parametrize(
    ("key", "data", "reason"),
    [
        ("courses/1/lessons/2/material/a.png", None, "unsupported format"),
        ("courses/1/lessons/2/material/big.txt", b"x" * (5 * 1024 * 1024 + 1), "file is too large"),
    ],
)
def test_skipped_job_is_reported(s3, sqs, key, data, reason):
    if data is not None:
        s3.objects[key] = data
    run_job(key)
    result = sqs.sent[0][1]
    assert (result["status"], result["reason"], result["text_key"]) == ("skipped", reason, None)


@pytest.mark.parametrize("body", [{"hello": "world"}, {"type": "material.process", "version": 2}])
def test_unknown_message_is_not_silently_deleted(s3, sqs, body):
    with pytest.raises(ValueError):
        handler.handler({"Records": [{"body": json.dumps(body)}]}, None)
    assert sqs.sent == []


def test_s3_upload_does_not_send_a_result(s3, sqs):
    s3.objects["ocr-uploads/a.txt"] = b"text"
    run("ocr-uploads/a.txt")
    assert sqs.sent == []
