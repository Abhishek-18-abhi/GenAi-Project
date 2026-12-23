"""Limit CPU, time, address space and text expansion outside the API process."""

import json
import os
import subprocess
import sys
from pathlib import Path
from threading import BoundedSemaphore

parser_slots = BoundedSemaphore(2)


def parse_range(data: bytes, start: int, count: int = 8, options: dict | None = None):
    if not parser_slots.acquire(timeout=15):
        raise TimeoutError("PDF parser busy")
    try:
        return _parse_range(data, start, count, options)
    finally:
        parser_slots.release()


def _parse_range(data, start, count, options, *, compact=False):
    if not data.startswith(b"%PDF-") or len(data) > 50 * 1024**2:
        raise ValueError("Invalid PDF")
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in (
            "SYSTEMROOT",
            "PATH",
            "TEMP",
            "TMP",
            "LD_LIBRARY_PATH",
            "PYTHONPATH",
            "PYTHONHOME",
        )
    }
    env["OMP_THREAD_LIMIT"] = "1"
    # Carry over the runtime package paths when the platform bootstraps sys.path.
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p and os.path.isabs(p))
    if compact:
        env["DOCUMIND_COMPACT_OCR"] = "1"
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("pdf_child.py")),
                str(start),
                str(count),
            ],
            input=json.dumps(options).encode() + b"\n" + data if options else data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=24,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if options:
            if proc.stdout[:1] not in (b"0", b"1") or len(proc.stdout) > 4_300_000:
                raise ValueError
            return proc.stdout[1:], proc.stdout[:1] == b"1"
        return json.loads(proc.stdout)
    except (subprocess.SubprocessError, ValueError) as exc:
        if start and count and not compact and not options:
            # Reopen a single page in a fresh bounded process after a batch failure.
            return _parse_range(data, start, 1, None, compact=True)
        raise ValueError("PDF unreadable or exceeds safe processing limits.") from exc


def inspect_pdf(data: bytes) -> int:
    return parse_range(data, 0)


def parse(data: bytes) -> list[str]:
    count = inspect_pdf(data)
    if count > 300:
        raise ValueError("Page limit exceeded.")
    pages = []
    while len(pages) < count:
        batch = parse_range(data, len(pages) + 1)
        if not batch:
            raise ValueError
        pages.extend(batch)
        if sum(map(len, pages)) > 4_000_000:
            raise ValueError("Text extraction limit exceeded.")
    if not any(pages):
        raise ValueError("No readable text. Upload a searchable PDF.")
    return pages
