"""Run in a disposable interpreter, without app credentials."""

import json
import os
import sys
import unicodedata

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
MAX_PIXELS = 1_800_000 if os.getenv("DOCUMIND_COMPACT_OCR") else 4_000_000


def page_text(page):
    # Small running headers and page numbers do not count as a usable text layer.
    text = page.get_text("text", sort=True).strip()
    if len(text) > 80000:
        raise ValueError
    if len(text) > 480:
        return text, None
    area = page.rect.get_area()
    if not area or not math.isfinite(area):
        raise ValueError
    scans = [pdf.Rect(i["bbox"]) & page.rect for i in page.get_image_info()]
    scanned = any(box.get_area() > area * 0.28 for box in scans)
    if len(text) > 80:
        # Long digital headers can hide an image-only body. Avoid re-OCR of
        # searchable scans when the large image already has text over it.
        words = page.get_text("words")
        if not any(
            box.get_area() > area * 0.5
            and not any(pdf.Rect(w[:4]).intersects(box) for w in words)
            for box in scans
        ):
            return text, None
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


def range_tables(page):
    """Recover repeated six-column filing grids, including unruled sample tables."""
    words = page.get_text("words")
    if not any(w[4].lower() == "least" for w in words):
        return []
    numeric = sorted(
        (w for w in words if re.fullmatch(r"\d[\d,]*", w[4])), key=lambda w: w[1]
    )
    bands = []
    for word in numeric:
        if not bands or word[1] - bands[-1][0][1] > 1:
            bands.append([])
        bands[-1].append(word)
    result = []
    for x, y, _, _, label, *_ in words:
        if label.lower() != "single":
            continue
        # Infer cell pitch from adjacent headings, then verify the printed order.
        headers = [
            w
            for w in words
            if abs(w[1] - y) < 1 and w[0] > x and w[4].lower() == "married"
        ]
        if len(headers) < 2:
            continue
        a, b = sorted(w[0] for w in headers)[:2]
        step = b - a
        if not 0.7 * step < a - x < 1.3 * step:
            continue
        left = x - 2.3 * step
        right = x + 3.85 * step
        cells = [[] for _ in range(6)]
        for word in words:
            if left <= word[0] < right and y - 1 <= word[1] < y + step:
                col = round((word[0] - x) / step) + 2
                if 0 <= col < 6:
                    cells[col].append((word[1], word[0], word[4]))
        names = [
            "".join(w[2] for w in sorted(c)).casefold().replace("-", "") for c in cells
        ]
        if not all(
            k in name
            for k, name in zip(
                ("atleast", "lessthan", "single", "jointly", "separately", "household"),
                names,
                strict=True,
            )
        ):
            continue
        lines = []
        for band in bands:
            if band[0][1] <= y + step:
                continue
            if lines and band[0][1] - lines[-1][1].y1 > step * 1.5:
                break
            row = sorted(w for w in band if left <= (w[0] + w[2]) / 2 < right)
            if len(row) != 6 or any(
                not 0.5 * step < v[2] - u[2] < 1.5 * step for u, v in zip(row, row[1:])
            ):
                continue
            rect = pdf.Rect(row[0][:4])
            for w in row[1:]:
                rect |= pdf.Rect(w[:4])
            header = "At least | Less than | Single | Married filing jointly | Married filing separately | Head of household"
            lines.append((header + " :: " + " | ".join(w[4] for w in row), rect))
        if len(lines) >= 2:
            result.append((pdf.Rect(left, y - 1, right, lines[-1][1].y1), lines))
    return result


def table_rows(page):
    grids = range_tables(page)
    if grids:
        return grids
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


def column_text(page, fallback):
    # Require substantial prose on both sides of a clear central gutter.
    mid = page.rect.width / 2
    blocks = page.get_text("blocks")
    left = [b for b in blocks if b[2] < mid]
    right = [b for b in blocks if b[0] > mid]
    across = [b for b in blocks if b[0] <= mid <= b[2]]
    if any(
        sum(len(b[4]) for b in group if len(b[4]) > 120) < 350
        for group in (left, right)
    ):
        return fallback
    top = max(min(b[1] for b in group if len(b[4]) > 120) for group in (left, right))
    if any(b[1] >= top and len(b[4]) > 120 for b in across):
        return fallback

    def prose(group):
        return "\n".join(
            unicodedata.normalize(
                "NFKC", clean(re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", b[4]))
            )
            for b in sorted(group, key=lambda b: (b[1], b[0]))
        )

    return "\n\f\n".join(
        prose(group)
        for group in (
            [b for b in across if b[1] < top],
            left,
            right,
            [b for b in across if b[1] >= top],
        )
        if group
    )


def formatted(page, text):
    tables = table_rows(page)
    if not tables:
        return column_text(page, text)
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
        matches = [
            box
            for _, rows in table_rows(page)
            for line, box in rows
            if clean(line) == clean(excerpt)
        ]
        if matches:
            return matches if len(matches) == 1 else []
    # Match the exact sequence and merge adjacent words into one rectangle per line.
    words = page.get_text(
        "words",
        textpage=layer,
        sort=layer is not None or column_text(page, text) == text,
    )

    def norm(s):
        return re.sub(r"[^\w]+", "", unicodedata.normalize("NFKC", s).casefold())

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
    combined = "".join(parts)
    if not wanted:
        return []
    # Avoid highlighting a substring inside a longer identifier or all
    # occurrences of a repeated quote. Ambiguous pages show the quote only.
    ends = {end for _, end, _ in spans}
    positions = [
        start
        for start, _, _ in spans
        if start + len(wanted) in ends and combined.startswith(wanted, start)
    ]
    if len(positions) != 1:
        return []
    pos = positions[0]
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
    long_edge = 260 if options.get("thumbnail") else 2048
    scale = min(2.4, long_edge / max(page.rect.width, page.rect.height))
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
