"""Local production parser and BGE load test, no database or queue writes."""

import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pymupdf as pdf


def sample(kind, n):
    with pdf.open() as doc:
        if kind == "scan":
            with pdf.open() as original:
                p = original.new_page()
                p.insert_text((55, 90), "Orchid station stores 48 boxes.", fontsize=21)
                image = p.get_pixmap().tobytes("png")
        if kind == "large":
            # A real, incompressible embedded image near the upload limit.
            image = pdf.Pixmap(
                pdf.csRGB, 4000, 4200, os.urandom(4000 * 4200 * 3), False
            )
        for i in range(n):
            p = doc.new_page()
            if kind == "scan":
                p.insert_image(p.rect, stream=image)
            elif kind == "table":
                from benchmark.corpus import BOOKS, draw

                draw(p, *BOOKS["dispatch"][0][:3])
            else:
                if kind == "large" and not i:
                    p.insert_image((20, 240, 500, 744), pixmap=image)
                p.insert_textbox(
                    (45, 45, 545, 220),
                    (
                        f"Orchid station inventory report for shipment {i + 1}. The northern depot received 48 cartons and returned twelve empty crates. "
                        * 4
                    ),
                    fontsize=11,
                )
        return doc.tobytes(deflate=kind == "scan")


def main():
    os.environ.update(
        VERCEL="1",
        DATABASE_URL="postgresql://localhost/documind",
        JWT_SECRET=secrets.token_urlsafe(48),
        EMBEDDING_BACKEND="onnx",
        LLM_PROVIDER="local",
    )
    start = time.monotonic()
    from app.services.embeddings import embed
    from app.services.pdf_parser import inspect_pdf
    from app.workers.ingestion import process

    parent = psutil.Process()
    stop = threading.Event()
    peak = [0]

    def monitor():
        while not stop.is_set():
            try:
                total = sum(
                    p.memory_info().rss
                    for p in [parent, *parent.children(recursive=True)]
                )
                peak[0] = max(peak[0], total)
            except psutil.Error:
                pass
            stop.wait(0.05)

    threading.Thread(target=monitor, daemon=True).start()
    cached = any(
        (Path(tempfile.gettempdir()) / "documind-weights").glob(
            "*/onnx/model_quantized.onnx"
        )
    )
    for i in range(2):
        t = time.monotonic()
        assert len(embed(["Library borrowers can renew books."])[0]) == 384
        print(
            json.dumps(
                {
                    "cached_before_start": cached,
                    "call": i + 1,
                    "embed_seconds": round(time.monotonic() - t, 3),
                    "elapsed": round(time.monotonic() - start, 3),
                    "peak_MiB": round(peak[0] / 2**20),
                }
            ),
            flush=True,
        )

    def run(data, n):
        assert inspect_pdf(data) == n
        job = {
            "checksum": hashlib.sha256(data).hexdigest(),
            "next_page": 1,
            "page_count": n,
            "chars": 0,
        }
        batches = []
        while True:
            t = time.monotonic()
            pages, parts, vectors, chars, done = process(data, job)
            assert len(parts) == len(vectors) and all(len(v) == 384 for v in vectors)
            assert all(p.strip() for p in pages)
            batches.append(time.monotonic() - t)
            job.update(chars=chars, next_page=job["next_page"] + len(pages))
            if done:
                assert job["next_page"] == n + 1
                return batches

    for kind, n, workers in [
        ("text", 100, 1),
        ("text", 300, 1),
        ("text", 100, 2),
        ("table", 150, 1),
        ("large", 100, 1),
        ("scan", 100, 1),
    ]:
        data = sample(kind, n)
        peak[0] = parent.memory_info().rss
        t = time.monotonic()
        with ThreadPoolExecutor(workers) as pool:
            batches = sum(
                list(pool.map(lambda _, blob=data: run(blob, n), range(workers))), []
            )
        print(
            json.dumps(
                {
                    "kind": kind,
                    "pages": n,
                    "workers": workers,
                    "bytes": len(data),
                    "batches": len(batches),
                    "seconds": round(time.monotonic() - t, 2),
                    "max_batch_seconds": round(max(batches), 2),
                    "peak_MiB": round(peak[0] / 2**20),
                }
            ),
            flush=True,
        )
        del data
    stop.set()


if __name__ == "__main__":
    main()
