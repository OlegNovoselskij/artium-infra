"""Text extraction: one function per file format. No AWS code here, so it is easy to test.

Every extractor returns the sections of a document in reading order:
{"page": page number or None, "headings": [path of headings], "text": the text}.
The sections are the input for chunking; joined together they are the plain text."""

import io
import re

from docx import Document
from docx.table import Table

from pdf_text import extract_pdf_pages


class ExtractionError(Exception):
    """The file itself is bad: retrying will not help."""


def section(text, page=None, headings=()):
    return {"page": page, "headings": list(headings), "text": text}


def extract_txt(data):
    text = data.decode("utf-8-sig").strip()
    return [section(text)] if text else []


def extract_pdf(data):
    # A PDF does not mark headings reliably, so its structure is the pages
    return [section(text, page=number) for number, text in extract_pdf_pages(data)]


def heading_level(paragraph):
    """1-9 for "Heading N", 0 for "Title", None for ordinary text."""
    name = paragraph.style.name if paragraph.style is not None else ""
    if name == "Title":
        return 0
    match = re.fullmatch(r"Heading ([1-9])", name or "")
    return int(match[1]) if match else None


def extract_docx(data):
    # Paragraphs and tables in document order. Headers, footers and text boxes are not read
    sections, path, lines, has_body = [], {}, [], False

    def close():
        text = "\n".join(lines).strip()
        if text:
            sections.append(section(text, headings=[path[level] for level in sorted(path)]))

    for block in Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Table):
            lines.extend(" | ".join(cell.text.strip() for cell in row.cells) for row in block.rows)
            has_body = True
            continue
        level = heading_level(block)
        if level is None or not block.text.strip():
            lines.append(block.text)
            has_body = has_body or bool(block.text.strip())
            continue
        if has_body:  # a heading with nothing under it stays with the next section
            close()
            lines, has_body = [], False
        path = {key: value for key, value in path.items() if key < level}
        path[level] = block.text.strip()
        lines.append(block.text)
    close()
    return sections


EXTRACTORS = {".txt": extract_txt, ".pdf": extract_pdf, ".docx": extract_docx}
# Pages of a PDF are separated by an empty line
SEPARATORS = {".pdf": "\n\n"}


def extract_sections(extension, data):
    try:
        return EXTRACTORS[extension](data)
    except Exception as error:  # parsers raise many different types on a broken file
        raise ExtractionError(f"{type(error).__name__}: {error}") from error


def join_sections(extension, sections):
    return SEPARATORS.get(extension, "\n").join(item["text"] for item in sections).strip()


def extract_text(extension, data):
    return join_sections(extension, extract_sections(extension, data))
