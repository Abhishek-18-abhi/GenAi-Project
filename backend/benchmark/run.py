"""Run from backend with python -m benchmark.run and an explicit BENCHMARK_DATABASE_URL."""

import argparse
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .corpus import BOOKS, generate
from .holdout import HOLDOUT
from .metrics import report
from .viewer import render

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REVISIONS = {
    "before": "64ffb459f1e0f23c558a2fe3f406638da1389013",
    "after": "30136f9f86cf7327acbbeff514001b90b1389d31",
}


CURRENT = {
    "before": "7efe3c3d3ad32bee555ce32ef649c8bfc8bb35a9",
    "after": "03caea4c176375e7ee85166b476617fdf6c8e082",
}


def run_version(work, name, commit, url):
    print(name, commit, flush=True)
    data = subprocess.check_output(
        ["git", "archive", "--format=zip", commit, "backend/app"], cwd=ROOT
    )
    target = work / name
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(target)
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in (
            "PATH",
            "SYSTEMROOT",
            "USERPROFILE",
            "HOME",
            "TEMP",
            "TMP",
            "TMPDIR",
            "LD_LIBRARY_PATH",
            "VIRTUAL_ENV",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
        )
    }
    env.update(
        VERCEL="1",
        PYTHONPATH=str(target / "backend"),
        DATABASE_URL=url,
        JWT_SECRET=secrets.token_urlsafe(48),
        LLM_PROVIDER="local",
        EMBEDDING_BACKEND="onnx",
        MIN_SIMILARITY="0.48",
        MIN_RELEVANCE="0.53",
        PYTHONUTF8="1",
    )
    subprocess.run(
        [
            sys.executable,
            str(HERE / "worker.py"),
            str(work / "pdf"),
            str(work / (name + ".jsonl")),
        ],
        env=env,
        cwd=target,
        check=True,
    )


def publish_report(work, out, expanded):
    revisions = CURRENT if expanded else REVISIONS
    report(work, out, revisions=revisions, holdout=set(HOLDOUT) if expanded else None)
    records = json.loads((out / "cases.json").read_text(encoding="utf8"))
    (out / "comparison.html").write_text(render(records, revisions), encoding="utf8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--expanded",
        action="store_true",
        help="Compare the latest pinned pair on 104 questions",
    )
    args = parser.parse_args()
    revisions = CURRENT if args.expanded else REVISIONS
    url = os.environ.get("BENCHMARK_DATABASE_URL")
    if not url:
        raise SystemExit(
            "Set BENCHMARK_DATABASE_URL to a disposable documind database with pgvector."
        )
    with tempfile.TemporaryDirectory(prefix="documind-eval-") as directory:
        work = Path(directory)
        generate(work / "pdf", BOOKS | HOLDOUT if args.expanded else BOOKS)
        for name, commit in revisions.items():
            run_version(work, name, commit, url)
        out = HERE / ("expanded" if args.expanded else "results")
        publish_report(work, out, args.expanded)


if __name__ == "__main__":
    main()
