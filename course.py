"""Launch the Streamlit client with the existing DocuMind API."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--api",
        default=os.environ.get("API_URL") or "https://genai-demo-documind.vercel.app",
        help="Trusted API origin without /api/v1",
    )
    parser.add_argument("--port", type=int, default=8502)
    args = parser.parse_args()
    target = urlsplit(args.api)
    local = target.hostname in {"127.0.0.1", "localhost", "::1"}
    if (
        not target.hostname
        or target.username is not None
        or target.query
        or target.fragment
        or target.path not in ("", "/")
        or not (target.scheme == "https" or (local and target.scheme == "http"))
    ):
        parser.error("Use a trusted HTTPS origin or a loopback HTTP origin.")
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")
    origin = args.api.rstrip("/")
    print(
        f"DocuMind API  {origin}\nStreamlit     http://127.0.0.1:{args.port}",
        flush=True,
    )
    return subprocess.call(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            "app.py",
            "--server.address",
            "127.0.0.1",
            "--server.port",
            str(args.port),
            "--browser.gatherUsageStats",
            "false",
            "--server.headless",
            "true",
        ],
        cwd=Path(__file__).resolve().parent / "frontend",
        env={**os.environ, "API_URL": origin},
    )


if __name__ == "__main__":
    raise SystemExit(main())
