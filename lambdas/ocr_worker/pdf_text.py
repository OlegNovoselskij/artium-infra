"""PDF text page by page, without the headers and footers that repeat on the pages."""

import io
import math
import re
from collections import Counter

import pdfplumber

# Top and bottom parts of a page where headers, footers and page numbers live
MARGIN = 0.08
# A margin line is a header or footer if it is on this share of the pages (0.4 also catches odd/even headers)
REPEAT_SHARE = 0.4
REPEAT_MIN_PAGES = 3
# Reading a page takes tens of milliseconds: a file with more pages could hit the Lambda timeout
MAX_PAGES = 600
# Share of words that must stay whole to trust the order in which the file draws its text
WHOLE_WORDS_SHARE = 0.98


def body_text(page):
    """PDF has no reading order, so there are two ways to get it, and each fails on some files:
    - the order in which the file draws the text keeps columns apart, but some editors (LibreOffice)
      draw letters out of order: words stick together;
    - sorting by position fixes that, but mixes the lines of two columns.
    The first one is used only if it keeps the words that sorting by position finds."""
    by_position = page.extract_text() or ""
    as_drawn = page.extract_text(use_text_flow=True) or ""
    words = Counter(by_position.split())
    whole = sum((words & Counter(as_drawn.split())).values())
    return as_drawn if whole >= WHOLE_WORDS_SHARE * sum(words.values()) else by_position


def line_key(text):
    return re.sub(r"\d+", "#", " ".join(text.split()))  # "Page 3" and "Page 4" are the same footer


def margin_lines(page):
    """The lines in the top and in the bottom margin of a page."""
    top_edge, bottom_edge = page.height * MARGIN, page.height * (1 - MARGIN)
    top, bottom = [], []
    for line in page.extract_text_lines(return_chars=False):
        middle = (line["top"] + line["bottom"]) / 2
        if middle <= top_edge:
            top.append(line["text"])
        elif middle >= bottom_edge:
            bottom.append(line["text"])
    return top, bottom


def remove_line(lines, wanted, from_end):
    """Removes the line closest to the start (or to the end) of the page that reads like `wanted`."""
    order = range(len(lines) - 1, -1, -1) if from_end else range(len(lines))
    for index in order:
        if line_key(lines[index]) == line_key(wanted):
            del lines[index]
            return


def extract_pdf_pages(data):
    """Returns (page number, text) for every page that has text. Only the text layer: no OCR."""
    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise ValueError(f"too many pages: {len(pdf.pages)}, the limit is {MAX_PAGES}")
        for page in pdf.pages:
            pages.append((body_text(page), *margin_lines(page)))
            page.close()  # drops the parsed objects: memory does not grow with every page

    seen = Counter(key for _, top, bottom in pages for key in {line_key(line) for line in top + bottom})
    needed = max(REPEAT_MIN_PAGES, math.ceil(len(pages) * REPEAT_SHARE))
    repeated = {key for key, count in seen.items() if count >= needed}

    result = []
    for number, (text, top, bottom) in enumerate(pages, start=1):
        lines = text.split("\n")
        # The text keeps its order: only whole lines that repeat in the margins are taken out
        for margin, from_end in ((top, False), (bottom, True)):
            for line in margin:
                if line_key(line) in repeated:
                    remove_line(lines, line, from_end)
        text = "\n".join(lines).strip()
        if text:
            result.append((number, text))
    return result
