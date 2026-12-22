"""Run in a disposable interpreter, without app credentials."""

import json
import sys

if sys.platform == "linux":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (15, 16))

import io
import math
import re
from contextlib import redirect_stdout
from pathlib import Path

import pymupdf as pdf

TESSDATA = str(Path(__file__).resolve().parents[1] / "tessdata")
MAX_PIXELS = 4_000_000


def page_text(page):
    # Small running headers and page numbers do not count as a usable text layer.
    text = page.get_text("text", sort=True).strip()
    if len(text) > 80000:
        raise ValueError
    if len(text) > 80:
        return text, None
    area = page.rect.get_area()
    if not area or not math.isfinite(area):
        raise ValueError
    scanned = any(
        (pdf.Rect(i["bbox"]) & page.rect).get_area() > area * 0.28
        for i in page.get_image_info()
    )
    if not scanned and (text or not page.get_images()):
        return text, None
    dpi = int(
        min(
            190,
            72 * math.sqrt(MAX_PIXELS / area),
            72 * 4096 / max(page.rect.width, page.rect.height),
        )
    )
    if dpi < 60:
        raise ValueError("Oversized scan")
    layer = page.get_textpage_ocr(language="eng", dpi=dpi, full=True, tessdata=TESSDATA)
    value = page.get_text("text", textpage=layer, sort=True).strip()
    return (value, layer) if value else (text, None)


def clean(cell):
    return " ".join((cell or "").split())


def table_rows(page):
    # Only interpret rectangular grids. Do not treat prose columns as tabular data.
    if not page.get_drawings():
        return []
    found = []
    try:
        for table in page.find_tables().tables:
            if not 2 <= table.col_count <= 80 or not 2 <= table.row_count <= 1000:
                continue
            rows = table.extract()
            header = " | ".join(clean(c) for c in rows[0])
            if not header.strip(" |"):
                continue
            lines = []
            for index, row in enumerate(rows[1:], 1):
                if not any(row):
                    continue
                # Repeat column names so each searchable row can stand alone.
                content = header + " :: " + " | ".join(clean(c) for c in row)
                lines.append((content, pdf.Rect(table.rows[index].bbox)))
            if lines:
                found.append((pdf.Rect(table.bbox), lines))
    except (ValueError, IndexError, RuntimeError, TypeError, AttributeError):
        return []
    return found


def formatted(page, text):
    tables = table_rows(page)
    if not tables:
        return text
    blocks = [
        (box.y0, box.x0, "\n".join(value for value, _ in lines))
        for box, lines in tables
    ]
    # Preserve body and footnotes even when a text block intersects a table.
    body = {}
    for x, y, right, bottom, word, block, line, _ in page.get_text("words", sort=True):
        if any(
            pdf.Point((x + right) / 2, (y + bottom) / 2) in box for box, _ in tables
        ):
            continue
        body.setdefault((block, line), [y, x, []])[2].append(word)
    blocks.extend((y, x, " ".join(words)) for y, x, words in body.values())
    return "\n".join(value for _, _, value in sorted(blocks))


def alternate_text(data, index):
    # Text-only fallback. No image codecs or raster extraction dependencies.
    from pdfminer.high_level import extract_text

    return extract_text(io.BytesIO(data), page_numbers=[index], maxpages=1).strip()


def extract(doc, start, count, data):
    if not start:
        return len(doc)
    pages = []
    for index in range(start - 1, min(start - 1 + count, len(doc))):
        page = doc[index]
        text, layer = page_text(page)
        if text and layer is None:
            text = formatted(page, text)
        elif not text and page.get_contents():
            text = alternate_text(data, index)
        if len(text) > 80000:
            raise ValueError
        pages.append(text.replace(chr(0), "").strip())
        # Give OCR its own checkpoint rather than exhausting the batch deadline.
        if layer is not None or sum(map(len, pages)) >= 80000:
            break
    return pages


def boxes(page, excerpt):
    text, layer = page_text(page)
    if layer is None and " :: " in excerpt:
        for _, rows in table_rows(page):
            for line, box in rows:
                if clean(line) == clean(excerpt):
                    return [box]
    # Match the exact sequence and merge adjacent words into one rectangle per line.
    words = page.get_text("words", textpage=layer, sort=True)

    def norm(s):
        return re.sub(r"[^\w]+", "", s.casefold())

    wanted = norm(excerpt)
    spans = []
    parts = []
    length = 0
    for word in words:
        value = norm(word[4])
        if not value:
            continue
        parts.append(value)
        spans.append((length, length + len(value), word))
        length += len(value)
    pos = "".join(parts).find(wanted)
    if pos < 0 or not wanted:
        return list(page.search_for(clean(excerpt), textpage=layer))[:60]
    lines = {}
    for start, end, w in spans:
        if end <= pos or start >= pos + len(wanted):
            continue
        key = (w[5], w[6])
        rect = pdf.Rect(w[:4])
        lines[key] = rect if key not in lines else lines[key] | rect
    return list(lines.values())[:60]


def render(doc, start, options):
    page = doc[start - 1]
    marks = boxes(page, options["excerpt"]) if options["excerpt"] else []
    for rect in marks:
        page.draw_rect(
            rect, color=None, fill=(1, 0.81, 0.10), fill_opacity=0.39, overlay=True
        )
    scale = min(2.4, 2048 / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, annots=False)
    image = pix.tobytes("jpeg", jpg_quality=85)
    if options["pdf"]:
        # Flatten into a fresh single-page PDF. Embedded scripts and links stay behind.
        with pdf.open() as output:
            sheet = output.new_page(width=page.rect.width, height=page.rect.height)
            sheet.insert_image(sheet.rect, stream=image)
            image = output.tobytes()
    return (b"1" if marks else b"0") + image


if __name__ == "__main__":
    try:
        start, count = int(sys.argv[1]), int(sys.argv[2])
        options = json.loads(sys.stdin.buffer.readline()) if count == 0 else None
        data = sys.stdin.buffer.read()
        with redirect_stdout(sys.stderr), pdf.open(stream=data, filetype="pdf") as doc:
            if (
                doc.needs_pass
                or not doc.is_pdf
                or not len(doc)
                or not 0 <= start <= len(doc)
            ):
                raise ValueError
            output = (
                render(doc, start, options)
                if options
                else json.dumps(extract(doc, start, count, data)).encode()
            )
        sys.stdout.buffer.write(output)
    except Exception:
        sys.exit(2)
