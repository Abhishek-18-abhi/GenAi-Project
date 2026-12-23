"""Mode-specific summary cache."""

import json
from uuid import UUID

from fastapi import APIRouter, HTTPException

from ...core.database import db
from ...core.security import CurrentUser
from ...llm.base import Usage
from ...llm.factory import provider
from ...schemas.requests import Summary
from ...services.budget import generation
from ...services.summarizer import summarize

router = APIRouter(prefix="/summaries")


@router.post("/{did}")
async def summary(did: UUID, body: Summary, u: CurrentUser) -> dict:

    keys = {"uid": u["id"], "did": did}
    async with db() as s:
        doc = await s.one(
            "SELECT summaries,page_count FROM documents WHERE id=:did AND user_id=:uid AND status='ready'",
            **keys,
        )
        if not doc:
            raise HTTPException(404, "Document unavailable.")
        cache_key = body.mode
        if body.mode in ("executive", "beginner"):
            cache_key += ":v3"
        elif body.mode == "sections" or doc["page_count"] > 20:
            cache_key += ":v2"
        if not body.regenerate and (cached := (doc["summaries"] or {}).get(cache_key)):
            return {"text": cached}
        pages = await s.rows(
            "SELECT page_number,content FROM document_pages WHERE user_id=:uid AND document_id=:did ORDER BY page_number",
            **keys,
        )
    stats = Usage()
    llm = provider()
    try:
        async with generation(llm, u["id"], f"summary:{did}:{body.mode}") as model:
            value = await summarize(pages, body.mode, model, stats)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - sanitize provider errors at the API boundary
        raise HTTPException(502, "Summary failed. Check model availability.") from None
    if stats.extractive:
        # Do not persist an outage response as the canonical summary.
        return {"text": value}
    async with db() as s:
        await s.rows(
            """UPDATE documents SET summaries=coalesce(summaries,'{}') || CAST(:data AS jsonb)
            WHERE id=:did AND user_id=:uid""",
            data=json.dumps({cache_key: value}),
            **keys,
        )
    return {"text": value}
