"""PDF extraction and recursive overlapping text chunking."""

import hashlib
import io
import re
from pypdf import PdfReader

from app.models import PageText, TextChunk


def compute_file_hash(file_bytes: bytes) -> str:
    """Return SHA-256 hex digest for deduplication and caching."""
    return hashlib.sha256(file_bytes).hexdigest()


def _clean_page_text(raw_text: str) -> str:
    """Normalize whitespace and strip NUL bytes while keeping paragraph boundaries intact."""
    text = raw_text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pdf_pages(file_bytes: bytes) -> list[PageText]:
    """Extract cleaned text page-by-page with 1-based page numbers."""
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

    if len(reader.pages) == 0:
        raise ValueError("Uploaded PDF contains zero pages.")

    pages: list[PageText] = []
    total_chars = 0
    for idx, page in enumerate(reader.pages, start=1):
        extracted = _clean_page_text(page.extract_text() or "")
        total_chars += len(extracted)
        if extracted:
            pages.append(PageText(page_number=idx, text=extracted))

    if total_chars < 30:
        raise ValueError(
            "No extractable text found. This looks like a scanned or image-only PDF."
        )

    return pages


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


def build_sample_pdf_bytes() -> bytes:
    """Generate a valid 3-page sample Gen AI PDF for instant onboarding demos."""
    pages_lines = [
        [
            "DocuMind AI Technical Whitepaper - Page 1: Hybrid Retrieval",
            "Retrieval-Augmented Generation (RAG) reduces LLM hallucinations by grounding answers",
            "in verified source passages retrieved at query time rather than relying on memory alone.",
            "DocuMind AI combines dense semantic embeddings (768-dim gemini-embedding-001) with",
            "Okapi BM25 lexical matching using Reciprocal Rank Fusion (RRF, k=60) so exact acronyms,",
            "formulas, and conceptual questions are retrieved with high precision.",
        ],
        [
            "DocuMind AI Technical Whitepaper - Page 2: Adaptive Summarization",
            "Long technical PDFs often exceed prompt limits or suffer from lost-in-the-middle recall.",
            "For documents up to 28,000 characters, DocuMind uses Direct Structured Synthesis.",
            "For larger documents, it switches to Map-Reduce: grouping pages into 11,000-character",
            "batches, summarizing each batch with gemini-3.5-flash-lite, and synthesizing a cohesive",
            "final summary with gemini-4-hydrogen while preserving [Page X] citations.",
        ],
        [
            "DocuMind AI Technical Whitepaper - Page 3: SaaS Multi-Tenancy & Evaluation",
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


def chunk_pages(
    document_id: str,
    pages: list[PageText],
    chunk_size: int = 900,
    overlap: int = 160,
) -> list[TextChunk]:
    """Convert extracted PDF pages into overlapping chunks with page metadata."""
    chunks: list[TextChunk] = []
    global_idx = 0

    for page in pages:
        for piece in _split_text_recursive(page.text, chunk_size, overlap):
            chunks.append(
                TextChunk(
                    document_id=document_id,
                    page_number=page.page_number,
                    chunk_index=global_idx,
                    content=piece,
                )
            )
            global_idx += 1

    return chunks


def build_sample_pdf_bytes() -> bytes:
    """Generate a valid 3-page sample Gen AI PDF for instant onboarding demos."""
    pages_lines = [
        [
            "DocuMind AI Technical Whitepaper - Page 1: Hybrid Retrieval",
            "Retrieval-Augmented Generation (RAG) reduces LLM hallucinations by grounding answers",
            "in verified source passages retrieved at query time rather than relying on memory alone.",
            "DocuMind AI combines dense semantic embeddings (768-dim gemini-embedding-001) with",
            "Okapi BM25 lexical matching using Reciprocal Rank Fusion (RRF, k=60) so exact acronyms,",
            "formulas, and conceptual questions are retrieved with high precision.",
        ],
        [
            "DocuMind AI Technical Whitepaper - Page 2: Adaptive Summarization",
            "Long technical PDFs often exceed prompt limits or suffer from lost-in-the-middle recall.",
            "For documents up to 28,000 characters, DocuMind uses Direct Structured Synthesis.",
            "For larger documents, it switches to Map-Reduce: grouping pages into 11,000-character",
            "batches, summarizing each batch with gemini-3.5-flash-lite, and synthesizing a cohesive",
            "final summary with gemini-4-hydrogen while preserving [Page X] citations.",
        ],
        [
            "DocuMind AI Technical Whitepaper - Page 3: SaaS Multi-Tenancy & Evaluation",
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
