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

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = Body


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
    assert "ocr-results/моя лекція.DOCX.extracted.txt" in s3.objects
    assert len(s3.objects) == 2


@pytest.mark.parametrize(
    ("key", "data", "message"),
    [
        ("ocr-uploads/scan.pdf", make_pdf(""), "needs ocr"),
        ("ocr-uploads/empty.txt", b"  \n", "no text"),
        ("ocr-uploads/broken.pdf", b"not a pdf", "file failed"),
    ],
)
def test_no_result_and_no_retry(s3, caplog, key, data, message):
    s3.objects[key] = data
    assert run(key) == {"processed": 1}  # no exception: SQS deletes the message
    assert list(s3.objects) == [key]
    assert message in caplog.text


@pytest.mark.parametrize(("key", "size"), [("ocr-uploads/a.png", 10), ("ocr-uploads/big.pdf", 6 * 1024 * 1024)])
def test_skipped_files_are_not_downloaded(s3, caplog, key, size):
    run(key, size)  # FakeS3 is empty: a download would raise KeyError
    assert "file skipped" in caplog.text


def test_s3_failure_is_raised_so_sqs_retries(s3):
    with pytest.raises(KeyError):
        run("ocr-uploads/missing.txt")


def test_s3_test_event_is_ignored(s3):
    handler.handler({"Records": [{"body": json.dumps({"Event": "s3:TestEvent"})}]}, None)
    assert s3.objects == {}
