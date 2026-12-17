"""Health, capability, model validation, and evaluation benchmark endpoints."""

import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, Depends, Query

from app.config import Settings, get_settings
from app.dependencies import get_ai_client, get_store
from app.models import SystemStatus
from app.services.llm_client import GeminiAIClient
from app.services.store import BaseStore

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=SystemStatus)
async def health_check(
    verify: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
    store: BaseStore = Depends(get_store),
    ai_client: GeminiAIClient = Depends(get_ai_client),
) -> SystemStatus:
    """Report backend readiness, storage backend, and validated Gemini model status."""
    model_health = await ai_client.validate_models(force=verify)
    return SystemStatus(
        app_name=settings.app_name,
        version=settings.app_version,
        storage_backend=store.backend_name,
        llm_configured=ai_client.is_configured,
        byok_active=False,
        llm_model=settings.gemini_model,
        embedding_model=settings.gemini_embedding_model,
        neon_auth_enabled=settings.is_neon_auth_enabled,
        neon_realtime_enabled=settings.is_neon_realtime_enabled,
        neon_object_storage_enabled=settings.is_object_storage_enabled,
        model_health=model_health,
    )


@router.get("/eval")
async def get_eval_report() -> dict:
    """Return latest RAG retrieval and ROUGE evaluation benchmark metrics."""
    eval_path = Path(__file__).resolve().parents[2] / "eval" / "eval_results.json"
    if eval_path.exists():
        raw = await asyncio.to_thread(eval_path.read_text, encoding="utf-8")
        return json.loads(raw)
    from eval.evaluate_rag import run_benchmark

    return await run_benchmark(use_live_gemini=False)
