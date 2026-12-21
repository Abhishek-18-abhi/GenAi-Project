"""Run from backend with python -m benchmark.run and an explicit BENCHMARK_DATABASE_URL."""

import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .corpus import generate
from .metrics import report
from .viewer import render

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REVISIONS = {
    "before": "64ffb459f1e0f23c558a2fe3f406638da1389013",
    "after": "30136f9f86cf7327acbbeff514001b90b1389d31",
}


def main():
    url = os.environ.get("BENCHMARK_DATABASE_URL")
    if not url:
        raise SystemExit(
            "Set BENCHMARK_DATABASE_URL to a disposable documind database with pgvector."
        )
    with tempfile.TemporaryDirectory(prefix="documind-eval-") as directory:
        work = Path(directory)
        generate(work / "pdf")
        for name, commit in REVISIONS.items():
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
        out = HERE / "results"
        report(work, out)
        records = json.loads((out / "cases.json").read_text(encoding="utf8"))
        (out / "comparison.html").write_text(render(records), encoding="utf8")


if __name__ == "__main__":
    main()
