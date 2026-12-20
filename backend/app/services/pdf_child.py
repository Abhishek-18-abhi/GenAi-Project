"""Run in a disposable interpreter, without app credentials."""

import json
import sys

if sys.platform == "linux":
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (15, 16))

import pymupdf


def extract(data, start, count):
    if not data.startswith(b"%PDF-"):
        raise ValueError
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or not doc.is_pdf or not len(doc):
            raise ValueError
        if not start:
            return len(doc)
        pages = []
        for i in range(start - 1, min(start - 1 + count, len(doc))):
            try:
                value = doc[i].get_text("text", sort=True)
            except (RuntimeError, ValueError):
                value = ""
            if not value.strip():
                import io

                import pdfplumber

                with pdfplumber.open(io.BytesIO(data), pages=[i + 1]) as alt:
                    value = alt.pages[0].extract_text() or ""
            if len(value) > 80000:
                raise ValueError
            pages.append(value.replace(chr(0), "").strip())
            if sum(map(len, pages)) >= 80000:
                break
        return pages


if __name__ == "__main__":
    try:
        result = extract(sys.stdin.buffer.read(), int(sys.argv[1]), int(sys.argv[2]))
        print(json.dumps(result))
    except Exception:
        sys.exit(2)
