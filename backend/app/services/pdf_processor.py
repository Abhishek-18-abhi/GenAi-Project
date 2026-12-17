"""PDF extraction, table-to-Markdown conversion, OCR fallback, and section-aware chunking."""

import asyncio
import hashlib
import io
import logging
from pathlib import Path
import re
from typing import Any
from pypdf import PdfReader

from app.models import PageText, TextChunk

logger = logging.getLogger(__name__)

_HEADING_NUMBERED_RE = re.compile(r"^(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+[A-Z][^\n]{2,80}$")
_HEADING_MD_RE = re.compile(r"^#{1,4}\s+\S[^\n]{1,80}$")
_KNOWN_SECTION_TITLES = frozenset(
    {
        "abstract",
        "introduction",
        "background",
        "related work",
        "methodology",
        "methods",
        "architecture",
        "system architecture",
        "experiments",
        "experimental setup",
        "evaluation",
        "results",
        "discussion",
        "limitations",
        "future work",
        "conclusion",
        "conclusions",
        "references",
        "appendix",
        "summary",
        "overview",
    }
)


def compute_file_hash(file_bytes: bytes) -> str:
    """Return SHA-256 hex digest for deduplication and caching."""
    return hashlib.sha256(file_bytes).hexdigest()


def sanitize_filename(raw_name: str | None) -> str:
    """Strip path traversal components and unsafe characters from uploaded filenames."""
    base = Path(str(raw_name or "document.pdf").replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" ._")
    if not cleaned:
        cleaned = "document"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    stem = cleaned[:-4][:100] or "document"
    return f"{stem}.pdf"


def _clean_page_text(raw_text: str) -> str:
    """Normalize whitespace and strip NUL bytes while keeping paragraph boundaries intact."""
    text = raw_text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def format_markdown_table(rows: list[list[Any]]) -> str:
    """Format an extracted 2D table matrix cleanly as Markdown."""
    cleaned_rows: list[list[str]] = []
    for row in rows:
        if not row:
            continue
        cells = [re.sub(r"\s+", " ", str(c or "").strip()).replace("|", "\\|") for c in row]
        if any(cells):
            cleaned_rows.append(cells)
    if len(cleaned_rows) < 2:
        return ""
    width = max(len(r) for r in cleaned_rows)
    if width < 2:
        return ""
    padded = [r + [""] * (width - len(r)) for r in cleaned_rows]
    header = "| " + " | ".join(padded[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n".join([header, sep, *body])


def _extract_tables_markdown_by_page(file_bytes: bytes, max_pages: int) -> dict[int, list[str]]:
    """Extract tables per page using pdfplumber when available, formatted as Markdown."""
    try:
        import pdfplumber  # type: ignore[import-not-found]
    except ImportError:
        return {}

    tables_by_page: dict[int, list[str]] = {}
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for idx, page in enumerate(pdf.pages[:max_pages], start=1):
                raw_tables = page.extract_tables() or []
                rendered = [md for tbl in raw_tables if (md := format_markdown_table(tbl))]
                if rendered:
                    tables_by_page[idx] = rendered
    except Exception as exc:
        logger.warning("pdfplumber table extraction skipped (%s): %s", type(exc).__name__, exc)
    return tables_by_page


def _ocr_scanned_pages_tesseract(file_bytes: bytes, max_pages: int) -> list[PageText]:
    """Attempt local Tesseract OCR via PyMuPDF rendering + pytesseract when installed."""
    try:
        import pymupdf
        import pytesseract  # type: ignore[import-not-found]
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return []

    pages: list[PageText] = []
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        logger.warning("PyMuPDF failed to open scanned PDF (%s): %s", type(exc).__name__, exc)
        return []

    try:
        for idx, page in enumerate(doc, start=1):
            if idx > max_pages:
                break
            try:
                pix = page.get_pixmap(dpi=180)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                ocr_txt = _clean_page_text(pytesseract.image_to_string(img) or "")
                if ocr_txt:
                    pages.append(PageText(page_number=idx, text=ocr_txt))
            except Exception as exc:
                logger.warning("Tesseract OCR failed on page %d: %s", idx, exc)
                if "not installed" in str(exc).lower() or "not found" in str(exc).lower():
                    break
    finally:
        doc.close()
    return pages


def _extract_embedded_page_images(file_bytes: bytes, max_pages: int) -> list[tuple[int, bytes, str]]:
    """Collect PNG/JPEG images from pages using PyMuPDF rendering or pypdf embedded images."""
    images: list[tuple[int, bytes, str]] = []
    try:
        import pymupdf

        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        try:
            for idx, page in enumerate(doc, start=1):
                if idx > max_pages:
                    break
                pix = page.get_pixmap(dpi=160)
                images.append((idx, pix.tobytes("png"), "image/png"))
        finally:
            doc.close()
        return images
    except ImportError:
        pass

    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        for idx, page in enumerate(reader.pages[:max_pages], start=1):
            for img in getattr(page, "images", [])[:2]:
                name = str(getattr(img, "name", "")).lower()
                mime = "image/jpeg" if name.endswith((".jpg", ".jpeg")) else "image/png"
                data = getattr(img, "data", b"")
                if data:
                    images.append((idx, bytes(data), mime))
                    break
    except Exception as exc:
        logger.warning("Embedded PDF image extraction failed: %s", exc)
    return images


def _extract_sync_core(
    file_bytes: bytes,
    max_pages: int = 150,
    enable_ocr: bool = True,
    enable_tables: bool = True,
) -> tuple[list[PageText], int]:
    """Validate %PDF magic bytes, extract text + Markdown tables, and try local Tesseract OCR."""
    if not file_bytes or file_bytes.lstrip()[:5] != b"%PDF-":
        raise ValueError("Invalid PDF file signature: missing %PDF- header.")

    try:
        reader = PdfReader(io.BytesIO(file_bytes))
    except Exception as exc:
        raise ValueError(f"Could not read PDF file: {exc}") from exc

    if reader.is_encrypted:
        try:
            decrypt_status = reader.decrypt("")
            if decrypt_status == 0:
                raise ValueError("PDF is password-protected and cannot be processed.")
        except Exception as exc:
            raise ValueError("PDF is password-protected and cannot be processed.") from exc

    num_pages = len(reader.pages)
    if num_pages == 0:
        raise ValueError("Uploaded PDF contains zero pages.")
    if num_pages > max_pages:
        raise ValueError(f"PDF exceeds maximum allowed page limit ({max_pages} pages).")

    tables_by_page = (
        _extract_tables_markdown_by_page(file_bytes, max_pages=max_pages)
        if enable_tables
        else {}
    )

    pages: list[PageText] = []
    total_chars = 0
    for idx, page in enumerate(reader.pages, start=1):
        extracted = _clean_page_text(page.extract_text() or "")
        total_chars += len(extracted)
        page_tables = tables_by_page.get(idx, [])
        if page_tables:
            table_block = "\n\n".join(
                f"### Table {t_i}\n{md}" for t_i, md in enumerate(page_tables, start=1)
            )
            extracted = f"{extracted}\n\n{table_block}".strip() if extracted else table_block
            total_chars += len(table_block)
        if extracted:
            pages.append(PageText(page_number=idx, text=extracted))

    if total_chars < 30 and enable_ocr:
        ocr_pages = _ocr_scanned_pages_tesseract(file_bytes, max_pages=max_pages)
        if sum(len(p.text) for p in ocr_pages) >= 20:
            return ocr_pages, num_pages

    return pages, num_pages


def extract_pdf_pages(
    file_bytes: bytes,
    max_pages: int = 150,
    enable_ocr: bool = True,
    enable_tables: bool = True,
) -> list[PageText]:
    """Extract cleaned page text, Markdown tables, and local OCR text synchronously."""
    pages, _ = _extract_sync_core(
        file_bytes, max_pages=max_pages, enable_ocr=enable_ocr, enable_tables=enable_tables
    )
    if sum(len(p.text) for p in pages) < 30:
        raise ValueError(
            "No extractable text found. This looks like a scanned or image-only PDF."
        )
    return pages


async def extract_pdf_pages_with_ocr(
    file_bytes: bytes,
    max_pages: int = 150,
    ai_client: Any = None,
    enable_ocr: bool = True,
    enable_tables: bool = True,
) -> list[PageText]:
    """Async extraction adding Gemini Vision OCR fallback when text & Tesseract yield <30 chars."""
    pages, num_pages = await asyncio.to_thread(
        _extract_sync_core,
        file_bytes,
        max_pages,
        enable_ocr,
        enable_tables,
    )
    if sum(len(p.text) for p in pages) >= 30:
        return pages

    if enable_ocr and ai_client is not None and getattr(ai_client, "is_configured", False):
        page_images = await asyncio.to_thread(_extract_embedded_page_images, file_bytes, max_pages)
        if page_images:
            sem = asyncio.Semaphore(3)

            async def _ocr_one(pg: int, raw: bytes, mime: str) -> PageText | None:
                async with sem:
                    try:
                        txt = _clean_page_text(await ai_client.ocr_page_image(raw, mime_type=mime))
                        return PageText(page_number=pg, text=txt) if txt else None
                    except Exception as exc:
                        logger.warning("Gemini Vision OCR failed on page %d: %s", pg, exc)
                        return None

            ocr_results = await asyncio.gather(
                *(_ocr_one(pg, raw, mime) for pg, raw, mime in page_images)
            )
            vision_pages = [p for p in ocr_results if p is not None]
            if sum(len(p.text) for p in vision_pages) >= 20:
                return sorted(vision_pages, key=lambda p: p.page_number)

    raise ValueError(
        f"No extractable text found across {num_pages} page(s). This appears to be a scanned PDF."
    )


def _is_heading_line(line: str) -> str | None:
    """Detect whether a single trimmed line represents a section heading."""
    s = line.strip()
    if not s or len(s) < 3 or len(s) > 85:
        return None
    if s.startswith("|") or s.startswith("---"):
        return None
    if s.endswith((".", "!", "?", ";", ",")):
        return None
    words = s.split()
    if len(words) > 10:
        return None
    clean_md = re.sub(r"^#+\s*", "", s).strip()
    if _HEADING_MD_RE.match(s) or _HEADING_NUMBERED_RE.match(s):
        return clean_md
    normalized = clean_md.title() if clean_md.isupper() else clean_md
    if clean_md.lower().rstrip(":") in _KNOWN_SECTION_TITLES:
        return normalized.rstrip(":")
    if s.isupper() and len(words) >= 1 and any(c.isalpha() for c in s):
        return normalized
    return None


def _split_sections_with_headings(page_text: str) -> list[tuple[str, str]]:
    """Split a page into logical (section_heading, section_body) segments."""
    lines = page_text.splitlines()
    segments: list[tuple[str, str]] = []
    cur_heading = ""
    buf: list[str] = []

    for line in lines:
        detected = _is_heading_line(line)
        if detected:
            existing = "\n".join(buf).strip()
            if existing:
                segments.append((cur_heading, existing))
                buf = []
            cur_heading = detected
            buf.append(line.strip())
        else:
            buf.append(line)

    tail = "\n".join(buf).strip()
    if tail:
        segments.append((cur_heading, tail))
    return segments or [("", page_text)]


def _split_text_recursive(text: str, chunk_size: int, overlap: int) -> list[str]:
    """Split text along natural boundaries with overlap to preserve context."""
    if len(text) <= chunk_size:
        return [text] if text.strip() else []

    separators = ["\n\n", "\n", ". ", " "]
    chunks: list[str] = []
    start = 0
    text_len = len(text)

    while start < text_len:
        end = min(start + chunk_size, text_len)
        if end < text_len:
            split_pos = -1
            search_floor = start + int(chunk_size * 0.5)
            for sep in separators:
                pos = text.rfind(sep, search_floor, end)
                if pos != -1:
                    split_pos = pos + len(sep)
                    break
            if split_pos > start:
                end = split_pos

        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= text_len:
            break
        next_start = max(start + 1, end - overlap)
        start = next_start

    return chunks


def chunk_pages(
    document_id: str,
    pages: list[PageText],
    chunk_size: int = 900,
    overlap: int = 160,
) -> list[TextChunk]:
    """Split extracted PDF pages into section-aware overlapping chunks with metadata."""
    chunks: list[TextChunk] = []
    global_idx = 0

    for page in pages:
        sections = _split_sections_with_headings(page.text)
        for heading, section_text in sections:
            for sub_idx, piece in enumerate(_split_text_recursive(section_text, chunk_size, overlap)):
                content = piece
                if (
                    heading
                    and sub_idx > 0
                    and heading.lower() not in piece[: len(heading) + 20].lower()
                    and len(heading) + 24 < chunk_size
                ):
                    content = f"[Section: {heading}]\n{piece}"
                chunks.append(
                    TextChunk(
                        document_id=document_id,
                        page_number=page.page_number,
                        chunk_index=global_idx,
                        content=content,
                        section_heading=heading,
                    )
                )
                global_idx += 1

    return chunks


def _candidate_search_phrases(query: str, max_phrases: int = 5) -> list[str]:
    """Generate clean search phrases from a citation query or snippet for PyMuPDF highlighting."""
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    if not cleaned:
        return []
    phrases: list[str] = []
    if len(cleaned) <= 90:
        phrases.append(cleaned)
    words = [w.strip(".,;:()[]{}\"'") for w in cleaned.split()]
    words = [w for w in words if len(w) >= 3]
    for size in (6, 4):
        if len(words) >= size:
            phrases.append(" ".join(words[:size]))
    # Fall back to longest distinctive non-stopword terms.
    distinctive = sorted(set(w for w in words if len(w) >= 5), key=len, reverse=True)
    for term in distinctive[:3]:
        if term not in phrases:
            phrases.append(term)
    return phrases[:max_phrases]


def find_citation_highlights(
    pdf_bytes: bytes,
    page_number: int,
    query: str,
    *,
    render_image: bool = False,
) -> dict[str, Any]:
    """Locate citation bounding boxes on `page_number` using PyMuPDF text search."""
    result: dict[str, Any] = {
        "page_number": max(1, int(page_number)),
        "query": query,
        "matched_terms": [],
        "boxes": [],
        "snippet": "",
        "image_data_url": "",
        "highlighter": "pymupdf",
    }
    try:
        import base64

        import pymupdf as fitz  # type: ignore[import-untyped]
    except ImportError:
        result["highlighter"] = "text_fallback"
        return result

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        idx = min(max(0, int(page_number) - 1), max(0, len(doc) - 1))
        if len(doc) == 0:
            return result
        page = doc[idx]
        rect = page.rect
        width = float(rect.width or 1.0)
        height = float(rect.height or 1.0)
        page_text = _clean_page_text(page.get_text("text") or "")
        result["snippet"] = page_text[:320]

        rects_found: list[Any] = []
        matched_terms: list[str] = []
        for phrase in _candidate_search_phrases(query):
            hits = page.search_for(phrase)
            if hits:
                matched_terms.append(phrase)
                rects_found.extend(hits[:8])
                if len(phrase.split()) >= 3:
                    break

        boxes: list[dict[str, float]] = []
        for r in rects_found[:16]:
            x0_pct = round(max(0.0, min(100.0, (float(r.x0) / width) * 100.0)), 2)
            y0_pct = round(max(0.0, min(100.0, (float(r.y0) / height) * 100.0)), 2)
            x1_pct = round(max(0.0, min(100.0, (float(r.x1) / width) * 100.0)), 2)
            y1_pct = round(max(0.0, min(100.0, (float(r.y1) / height) * 100.0)), 2)
            boxes.append(
                {
                    "x0": x0_pct,
                    "y0": y0_pct,
                    "x1": x1_pct,
                    "y1": y1_pct,
                    "width": round(max(0.5, x1_pct - x0_pct), 2),
                    "height": round(max(0.5, y1_pct - y0_pct), 2),
                }
            )
            if render_image:
                page.add_highlight_annot(r)

        if render_image:
            pix = page.get_pixmap(matrix=fitz.Matrix(1.4, 1.4), alpha=False)
            png_b64 = base64.b64encode(pix.tobytes("png")).decode("ascii")
            result["image_data_url"] = f"data:image/png;base64,{png_b64}"

        result["page_number"] = idx + 1
        result["matched_terms"] = matched_terms
        result["boxes"] = boxes
        return result
    finally:
        doc.close()


def build_sample_pdf_bytes() -> bytes:
    """Generate a valid 3-page sample Gen AI PDF for instant onboarding demos."""
    pages_lines = [
        [
            "PaperLens Technical Whitepaper - Page 1: Hybrid Retrieval",
            "Retrieval-Augmented Generation (RAG) reduces LLM hallucinations by grounding answers",
            "in verified source passages retrieved at query time rather than relying on memory alone.",
            "PaperLens combines dense semantic embeddings (768-dim gemini-embedding-001) with",
            "Okapi BM25 lexical matching using Reciprocal Rank Fusion (RRF, k=60) so exact acronyms,",
            "formulas, and conceptual questions are retrieved with high precision.",
        ],
        [
            "PaperLens Technical Whitepaper - Page 2: Adaptive Summarization",
            "Long technical PDFs often exceed prompt limits or suffer from lost-in-the-middle recall.",
            "For documents up to 28,000 characters, PaperLens uses Direct Structured Synthesis.",
            "For larger documents, it switches to Map-Reduce: grouping pages into 11,000-character",
            "batches, summarizing each batch with gemini-3.5-flash-lite, and synthesizing a cohesive",
            "final summary with gemini-4-hydrogen while preserving [Page X] citations.",
        ],
        [
            "PaperLens Technical Whitepaper - Page 3: SaaS Multi-Tenancy & Evaluation",
            "Every chunk in PostgreSQL (pgvector) or local SQLite is tagged with user_id, doc_id,",
            "and page_number so vector queries strictly isolate each user workspace.",
            "Automated evaluation benchmarks in eval/evaluate_rag.py track Hit@1, Hit@3, Mean",
            "Reciprocal Rank (MRR), and ROUGE-1 / ROUGE-L F1 scores across test corpora.",
        ],
    ]

    objects: list[bytes] = []

    def _add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = _add_obj(b"")
    pages_id = _add_obj(b"")
    font_id = _add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for lines in pages_lines:
        commands = ["BT", "/F1 11 Tf", "50 750 Td", "18 TL"]
        for idx, line in enumerate(lines):
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if idx == 0:
                commands.append(f"({safe}) Tj")
            else:
                commands.append(f"T* ({safe}) Tj")
        commands.append("ET")
        stream = "\n".join(commands).encode("latin-1")
        content_obj = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"\nendstream"
        )
        content_id = _add_obj(content_obj)
        page_obj = (
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        ).encode("ascii")
        page_ids.append(_add_obj(page_obj))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )

    output = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{idx} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")

    xref_pos = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        output.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    output.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(output)
