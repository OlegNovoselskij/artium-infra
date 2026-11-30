"""Text extraction: one function per file format. No AWS code here, so it is easy to test."""

import io

from docx import Document
from docx.table import Table
from pypdf import PdfReader


class ExtractionError(Exception):
    """The file itself is bad: retrying will not help."""


def extract_txt(data):
    return data.decode("utf-8-sig")


def extract_pdf(data):
    # Only the text layer. Scanned pages give an empty string (OCR is the next step)
    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(page for page in pages if page)


def extract_docx(data):
    # Paragraphs and tables in document order. Headers, footers and text boxes are not read
    lines = []
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        else:
            lines.append(block.text)
    return "\n".join(lines)


EXTRACTORS = {".txt": extract_txt, ".pdf": extract_pdf, ".docx": extract_docx}


def extract_text(extension, data):
    try:
        return EXTRACTORS[extension](data).strip()
    except Exception as error:  # parsers raise many different types on a broken file
        raise ExtractionError(f"{type(error).__name__}: {error}") from error
