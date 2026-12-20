"""Mode-specific summary cache."""

import json
from uuid import UUID

from fastapi import APIRouter, HTTPException

from ...core.database import db
from ...core.security import CurrentUser
from ...llm.base import Usage
from ...llm.factory import provider
from ...schemas.requests import Summary
from ...services.summarizer import summarize
from ...services.usage_service import meter, usage

router = APIRouter(prefix="/summaries")


@router.post("/{did}")
async def summary(did: UUID, body: Summary, u: CurrentUser) -> dict:
    keys = {"uid": u["id"], "did": did}
    async with db() as s:
        doc = await s.one(
            "SELECT summaries FROM documents WHERE id=:did AND user_id=:uid AND status='ready'",
            **keys,
        )
        if not doc:
            raise HTTPException(404, "Document unavailable.")
        if cached := (doc["summaries"] or {}).get(body.mode):
            return {"text": cached}
        pages = await s.rows(
            "SELECT page_number,content FROM document_pages WHERE user_id=:uid AND document_id=:did ORDER BY page_number",
            **keys,
        )
    stats = Usage()
    llm = provider()
    try:
        value = await summarize(pages, body.mode, llm, stats)
    except Exception:  # noqa: BLE001 - sanitize provider errors at the API boundary
        raise HTTPException(502, "Summary failed. Check model availability.") from None
    async with db() as s:
        plan = await usage(s, u["id"])
        await s.rows(
            """UPDATE documents SET summaries=coalesce(summaries,'{}') || CAST(:data AS jsonb)
            WHERE id=:did AND user_id=:uid""",
            data=json.dumps({body.mode: value}),
            **keys,
        )
        await meter(s, u["id"], plan["id"], tokens=stats.tokens)
    return {"text": value}
