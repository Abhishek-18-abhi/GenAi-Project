"""Bounded PDF inspection and extraction. PyMuPDF runs under a process lock."""

import io
from threading import Lock

import pdfplumber
import pymupdf as fitz

lock = Lock()


def inspect_pdf(data: bytes) -> int:
    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF header.")
    with lock, fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not doc.is_pdf or not len(doc):
            raise ValueError("Locked or empty PDF.")
        return len(doc)


def parse(data: bytes) -> list[str]:
    """Retry missing text with pdfplumber and preserve empty page offsets."""
    with lock, fitz.open(stream=data, filetype="pdf") as doc:
        pages = []
        for page in doc:
            try:
                value = page.get_text("text", sort=True)
            except (ValueError, RuntimeError):
                value = ""
            pages.append(value.replace(chr(0), "").strip())
    if not all(pages):
        with pdfplumber.open(io.BytesIO(data)) as fallback:
            for i, value in enumerate(pages):
                if not value:
                    pages[i] = (
                        (fallback.pages[i].extract_text() or "")
                        .replace(chr(0), "")
                        .strip()
                    )
    if not any(pages):
        raise ValueError("No readable text. Upload a searchable PDF.")
    if sum(map(len, pages)) > 4_000_000:
        raise ValueError("Text extraction limit exceeded.")
    return pages
