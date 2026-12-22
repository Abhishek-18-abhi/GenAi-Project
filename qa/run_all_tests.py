"""Run the public demo and a private, freshly migrated local test deployment."""

import datetime
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import psycopg

repo = Path(__file__).resolve().parents[1]
project = os.environ["QA_NEON_PROJECT"]
if not re.fullmatch("[a-z0-9-]+", project):
    raise ValueError("Invalid project name")


def neon(*args):
    cmd = shutil.which("neon.cmd" if os.name == "nt" else "neon")
    if not cmd:
        raise RuntimeError("Install the Neon CLI and sign in first")
    proc = subprocess.run(
        [cmd, *args, "--project-id", project],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode:
        raise RuntimeError("Neon CLI failed during " + args[0])
    return proc.stdout.strip()


def main():
    now = datetime.datetime.now(datetime.UTC)
    name = "qa-browser-" + secrets.token_hex(5)
    branch = json.loads(
        neon(
            "branches",
            "create",
            "--name",
            name,
            "--parent",
            "main",
            "--schema-only",
            "--expires-at",
            (now + datetime.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "-o",
            "json",
        )
    )["branch"]
    if (
        branch["name"] != name
        or not re.fullmatch("br-[a-z0-9-]+", branch["id"])
        or not branch.get("expires_at")
    ):
        raise RuntimeError("Could not verify disposable QA branch")
    print("Created disposable branch", name, flush=True)
    neon(
        "databases",
        "create",
        "--branch",
        branch["id"],
        "--name",
        "qa_control",
        "--owner-name",
        "documind_owner",
        "-o",
        "json",
    )
    url = neon(
        "connection-string",
        branch["id"],
        "--database-name",
        "qa_control",
        "--role-name",
        "documind_owner",
    )
    if "/qa_control?" not in url:
        raise RuntimeError("No QA control database")
    with psycopg.connect(url, autocommit=True) as db:
        if db.execute("select current_database()").fetchone()[0] != "qa_control":
            raise RuntimeError("Unexpected database")
        db.execute("ALTER DATABASE documind RENAME TO empty_schema")
        db.execute("CREATE DATABASE documind")
    url = url.replace("/qa_control?", "/documind?")
    output = Path(os.getenv("QA_OUTPUT", repo / "qa-output")).resolve() / name
    output.mkdir(exist_ok=False, parents=True)
    print(output, flush=True)
    with tempfile.TemporaryDirectory() as storage:
        env = dict(
            os.environ,
            TEST_NEON="1",
            DATABASE_URL=url,
            DATABASE_URL_UNPOOLED=url,
            JWT_SECRET=secrets.token_urlsafe(48),
            NEON_AUTH_BASE_URL="",
            BILLING_ENABLED="false",
            LLM_PROVIDER="local",
            EMBEDDING_BACKEND="onnx",
            STORAGE=storage,
            QA_RUN=str(output),
            QA_SUMMARY_PROOF=str(output / "summary-recheck.png"),
            API_URL="http://127.0.0.1:18954",
            PYTHONPATH=str(repo / "backend")
            + os.pathsep
            + os.environ.get("PYTHONPATH", ""),
        )
        env.pop("VERCEL", None)
        for args in (
            ["-m", "alembic", "upgrade", "head"],
            [str(repo / "qa" / "browser_regression.py")],
            [str(repo / "qa" / "journey.py")],
        ):
            subprocess.run(
                [sys.executable, *args], cwd=repo / "backend", env=env, check=True
            )


if __name__ == "__main__":
    main()
