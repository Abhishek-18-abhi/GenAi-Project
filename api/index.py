"""Hosted entry point. Local clients can still run backend/serve.py."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
if os.getenv("VERCEL"):
    from app.core.origin import deployment_origin

    origin = deployment_origin(os.environ)
    os.environ.update(
        LLM_PROVIDER="gateway",
        EMBEDDING_BACKEND="onnx",
        STORAGE="/tmp/documind",
        HF_HUB_OFFLINE="1",
        AUTH_ORIGIN=origin,
        ORIGINS=origin,
    )
    if not os.getenv("NEON_AUTH_BASE_URL"):
        raise RuntimeError("Managed authentication required")
    # Initialize the bundled encoder once, before the instance accepts requests.
    from app.services.embeddings import provider

    provider()
from app.main import app

__all__ = ["app"]
