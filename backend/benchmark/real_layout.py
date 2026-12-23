"""Run python -m benchmark.real_layout with a disposable DATABASE_URL and cached models."""

import asyncio
import hashlib
import json
import os
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf as pdf

from . import metrics

SOURCES = {
    "apollo": (
        "https://ntrs.nasa.gov/api/citations/19700008096/downloads/19700008096.pdf",
        12,
        13,
        "3314D99654EBB2AC3E3EF0AB70A84BE9519A5F071CF1362118B2B20A6F161DEA",
    ),
    "paper": (
        "https://arxiv.org/pdf/1512.03385",
        1,
        2,
        "1E0651B6810ECBA34A3DBC5B5B0209226F889004607C1F203540A48D64E5A93A",
    ),
    "tables": (
        "https://www.irs.gov/pub/irs-prior/i1040gi--2023.pdf",
        65,
        67,
        "90C8759C7A829D8C74296187CDBDB47BC9025480FFFC41FF5E7225889C8FEA7E",
    ),
}


def prepare(root, cache):
    for name, (url, start, end, digest) in SOURCES.items():
        path = cache / (name + ".pdf")
        if not path.exists():
            with urllib.request.urlopen(url, timeout=90) as response:
                data = response.read()
        else:
            data = path.read_bytes()
        if hashlib.sha256(data).hexdigest().upper() != digest:
            raise ValueError(f"Source changed: {name}")
        if not path.exists():
            path.write_bytes(data)
        with pdf.open(stream=data, filetype="pdf") as source, pdf.open() as doc:
            for n in range(start, end + 1):
                if name == "apollo":
                    p = source[n - 1]
                    page = doc.new_page(width=p.rect.width, height=p.rect.height)
                    page.insert_image(page.rect, stream=p.get_pixmap(dpi=160).tobytes())
                else:
                    doc.insert_pdf(source, from_page=n - 1, to_page=n - 1)
            doc.save(root / path.name)


def main():
    os.environ["VERCEL"] = "1"
    from . import worker

    cases = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf8"))
    cache = Path(__file__).resolve().parents[2] / "qa-output"
    cache.mkdir(exist_ok=True)
    questions = []
    for group, docs in cases.items():
        for name, checks in docs.items():
            for question, text, page in checks:
                questions.append(
                    dict(
                        id=len(questions) + 1,
                        group=group,
                        document=name,
                        question=question,
                        evidence=[text],
                        page=page - SOURCES[name][1] + 1,
                        library=False,
                    )
                )
    with TemporaryDirectory(dir=cache) as folder:
        root = Path(folder)
        prepare(root, cache)
        (root / "questions.json").write_text(json.dumps(questions), encoding="utf8")
        output = cache / "layout.jsonl"
        asyncio.run(worker.main(root, output))
    results = [
        json.loads(line) for line in output.read_text(encoding="utf8").splitlines()
    ]
    failed = False
    for group in cases:
        checks = []
        for case, result in zip(questions, results, strict=True):
            if case["group"] != group:
                continue
            scores = metrics.score(case, result)
            passed = all(scores[k] for k in ("top1", "visible", "covered"))
            checks.append(passed)
            if not passed:
                print("Miss", case["id"], case["question"])
        print(group, sum(checks), "/", len(checks))
        if group == "regression" and not all(checks):
            failed = True
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
