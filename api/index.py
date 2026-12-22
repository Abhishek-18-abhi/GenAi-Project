"""Hosted entry point. Local clients can still run backend/serve.py."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
if os.getenv("VERCEL"):
    from app.core.origin import deployment_origin
    origin=deployment_origin(os.environ)
    os.environ.update(
        LLM_PROVIDER=os.getenv("LLM_PROVIDER", "local"),
        EMBEDDING_BACKEND="onnx",
        STORAGE="/tmp/documind",
        HF_HOME="/tmp/huggingface",
        HF_HUB_DISABLE_XET="1",
        HF_HUB_DOWNLOAD_TIMEOUT="60",
        AUTH_ORIGIN=origin,
        ORIGINS=origin,
    )
    if not os.getenv("NEON_AUTH_BASE_URL"):
        raise RuntimeError("Managed authentication required")
from app.main import app

__all__ = ["app"]
