"""Export document summaries and Q&A transcripts to Markdown and PDF."""

from __future__ import annotations

from typing import Any


def build_export_markdown(
    document: dict[str, Any],
    messages: list[dict[str, Any]],
) -> str:
    """Render summaries and Q&A transcript as a portable Markdown study pack."""
    filename = str(document.get("filename") or "document.pdf")
    lines: list[str] = [
        f"# {filename} - PaperLens Study Export",
        "",
        f"- **Pages:** {int(document.get('page_count') or 0)}",
        f"- **Indexed Chunks:** {int(document.get('chunk_count') or 0)}",
        "",
    ]
    summaries: dict[str, str] = document.get("summaries") or {}
    if summaries:
        for mode, text in summaries.items():
            if text and str(text).strip():
                lines.extend([f"## Summary ({mode.title()})", "", str(text).strip(), ""])
    else:
        lines.extend(["## Summary", "", "_No generated summary saved yet._", ""])

    lines.extend(["## Q&A Transcript", ""])
    if not messages:
        lines.append("_No Q&A messages recorded yet._")
    else:
        for msg in messages:
            role = str(msg.get("role") or "user")
            content = str(msg.get("content") or "").strip()
            if role == "user":
                lines.extend([f"### Question: {content}", ""])
            else:
                lines.extend([content, ""])
    return "\n".join(lines).strip() + "\n"


def _minimal_pdf_fallback(title: str, text_body: str) -> bytes:
    """Generate a valid single/multi-line pure-Python PDF fallback if PyMuPDF is absent."""
    def _esc(s: str) -> str:
        ascii_safe = s.encode("latin-1", "replace").decode("latin-1")
        return ascii_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    lines = [title, "=" * min(60, len(title)), ""] + text_body.splitlines()
    clipped = [ln[:92] for ln in lines[:48]]
    content_cmds = ["BT", "/F1 10 Tf", "48 760 Td", "14 TL"]
    for idx, line in enumerate(clipped):
        op = "Tj" if idx == 0 else "T* (" + _esc(line) + ") Tj"
        if idx == 0:
            content_cmds.append("(" + _esc(line) + ") Tj")
        else:
            content_cmds.append(op)
    content_cmds.append("ET")
    stream_bytes = "\n".join(content_cmds).encode("latin-1", "replace")

    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream_bytes)} >> stream\n".encode("ascii") + stream_bytes + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(out)


def build_export_pdf(
    document: dict[str, Any],
    messages: list[dict[str, Any]],
) -> bytes:
    """Render document summary & chat transcript as a real PDF download."""
    markdown_text = build_export_markdown(document, messages)
    title = f"{document.get('filename') or 'document'} - PaperLens Export"
    try:
        import pymupdf as fitz  # type: ignore[import-untyped]
    except ImportError:
        return _minimal_pdf_fallback(title, markdown_text)

    pdf = fitz.open()
    page_w, page_h = 595, 842
    margin = 44
    line_height = 14
    y = margin
    page = pdf.new_page(width=page_w, height=page_h)

    for raw_line in markdown_text.splitlines():
        wrapped_segments = [raw_line[i : i + 88] for i in range(0, max(1, len(raw_line)), 88)]
        for seg in wrapped_segments:
            if y > page_h - margin - 18:
                page = pdf.new_page(width=page_w, height=page_h)
                y = margin
            clean = seg.lstrip("#").strip() if seg.startswith("#") else seg
            fontsize = 13 if seg.startswith("# ") else (11 if seg.startswith("##") else 9.5)
            page.insert_text((margin, y), clean, fontsize=fontsize, fontname="helv")
            y += line_height + (4 if seg.startswith("#") else 0)
    data = bytes(pdf.tobytes())
    pdf.close()
    return data
