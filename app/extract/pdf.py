"""PDF -> clean text, with an OCR fallback for scanned filings."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import pymupdf

from .clean import assemble, block_to_paragraph

log = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 60   # below this a page is treated as image-only and sent to OCR
MIN_TOTAL_CHARS = 500


class ExtractionError(Exception):
    pass


@dataclass
class ExtractedDoc:
    text: str
    pages: int
    ocr_used: bool


def extract_pdf(data: bytes) -> ExtractedDoc:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # pymupdf raises several different types for broken files
        raise ExtractionError(f"unreadable PDF: {exc}") from exc
    if doc.needs_pass and not doc.authenticate(""):
        raise ExtractionError("PDF is password protected")

    pages: list[list[str]] = []
    ocr_pages = 0
    ocr_available = True
    for page in doc:
        paras = _paragraphs(page)
        if sum(map(len, paras)) < MIN_CHARS_PER_PAGE and ocr_available:
            ocr = _ocr_paragraphs(page)
            if ocr is None:
                ocr_available = False
            elif ocr:
                paras, ocr_pages = ocr, ocr_pages + 1
        pages.append(paras)

    text = assemble(pages)
    if len(text) < MIN_TOTAL_CHARS:
        hint = "" if ocr_available else " (looks scanned and OCR is unavailable: install tesseract-ocr)"
        raise ExtractionError(f"extracted only {len(text)} characters{hint}")
    return ExtractedDoc(text=text, pages=len(pages), ocr_used=ocr_pages > 0)


def _paragraphs(page: "pymupdf.Page", textpage=None) -> list[str]:
    blocks = page.get_text("blocks", textpage=textpage) if textpage else page.get_text("blocks")
    text_blocks = [b for b in blocks if b[6] == 0 and b[4].strip()]
    ordered = _reading_order(text_blocks, page.rect.width)
    return [p for p in (block_to_paragraph(b[4]) for b in ordered) if p]


def _ocr_paragraphs(page: "pymupdf.Page") -> list[str] | None:
    """OCR one page. Returns None when OCR is not available at all (no tesseract)."""
    try:
        textpage = page.get_textpage_ocr(language="eng", dpi=200, full=True)
    except Exception as exc:
        log.warning("OCR unavailable: %s", exc)
        return None
    return _paragraphs(page, textpage)


def _reading_order(blocks: list[tuple], width: float) -> list[tuple]:
    """Top-to-bottom for single-column pages; left column then right column for two-column pages."""
    mid = width / 2
    left = [b for b in blocks if b[2] <= mid * 1.08]
    right = [b for b in blocks if b[0] >= mid * 0.92]
    if len(left) >= 4 and len(right) >= 4 and len(left) + len(right) >= 0.8 * len(blocks):
        spanning = [b for b in blocks if b not in left and b not in right]
        top = min(b[1] for b in left + right)
        head = sorted((b for b in spanning if b[1] < top), key=lambda b: b[1])
        tail = sorted((b for b in spanning if b[1] >= top), key=lambda b: b[1])
        return head + sorted(left, key=lambda b: b[1]) + sorted(right, key=lambda b: b[1]) + tail
    return sorted(blocks, key=lambda b: (round(b[1] / 3), b[0]))
