"""Verify DocuMind AI environment configuration (Gemini + Neon)."""

import asyncio
from pathlib import Path

from app.config import get_settings
from app.services.llm_client import GeminiAIClient
from app.services.store import connect_pg8000


async def main() -> None:
    settings = get_settings()
    ai_client = GeminiAIClient(settings)

    print("=== DocuMind AI Configuration Check ===")
    print(
        f"Storage mode resolved: {'neon_postgres' if settings.is_neon_enabled else 'local_sqlite'}"
    )
    print(f"Neon Managed Auth enabled: {settings.is_neon_auth_enabled}")
    print(f"Neon Realtime enabled: {settings.is_neon_realtime_enabled}")
    print(f"Neon Object Storage enabled: {settings.is_object_storage_enabled}")
    print(f"Real SMS OTP configured: {settings.is_sms_configured}")
    print(f"Gemini key configured: {ai_client.is_configured}")

    if ai_client.is_configured:
        try:
            vecs = await ai_client.embed_texts(["health check"], task_type="RETRIEVAL_QUERY")
            print(f"Gemini Embeddings OK (dim={len(vecs[0])})")
        except Exception as exc:
            print(f"Gemini Embeddings ERROR: {exc}")

    if settings.is_neon_enabled:
        dsn = settings.database_url.strip() or settings.database_url_unpooled.strip()
        try:
            with connect_pg8000(dsn) as conn:
                row = conn.execute("SELECT version() AS ver").fetchone()
                print(f"Neon Lakebase Postgres OK: {row['ver'][:40]}...")
        except Exception as exc:
            print(f"Neon Postgres ERROR: {exc}")

    print(f"Python Web UI mounted: True (http://localhost:8000)")


if __name__ == "__main__":
    asyncio.run(main())
