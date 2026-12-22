"""Read-only tools for ready PDFs in the current library."""

import asyncio
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ...core.database import db
from ...core.security import CurrentUser
from ...services.limits import limit
from ...services.tools import compare, extract, spreadsheet, study

router = APIRouter(prefix="/tools")


class Task(BaseModel):
    action: Literal["extract", "study", "compare"]
    document_id: UUID
    other_id: UUID | None = None
    fields_only: bool = False


async def read(uid, did, fields_only=False):
    async with db() as s:
        pages = await s.rows(
            """WITH pages AS (
        SELECT p.page_number,p.content,
               sum(length(p.content)) OVER (ORDER BY p.page_number) AS chars
        FROM document_pages p
        JOIN documents d ON d.id=p.document_id AND d.user_id=p.user_id
        WHERE p.user_id=:uid AND d.user_id=:uid AND d.id=:did AND d.status='ready'
        )
        SELECT page_number,content,total FROM (SELECT *,max(chars) OVER () AS total FROM pages) bounded WHERE chars-length(content)<240000
        ORDER BY page_number""",
            uid=uid,
            did=did,
        )
    if not pages:
        raise HTTPException(404, "Document unavailable.")
    rows, partial = await asyncio.to_thread(extract, pages, fields_only)
    return rows, partial or sum(len(p["content"]) for p in pages) < pages[0]["total"]


@router.post("")
async def tools(body: Task, u: CurrentUser) -> dict:
    uid = u["id"]
    if body.action == "compare" and (
        not body.other_id or body.other_id == body.document_id
    ):
        raise HTTPException(422, "Choose two different documents.")
    await limit("tools", str(uid), 20)
    rows, partial = await read(uid, body.document_id, body.fields_only)
    if body.action == "compare":
        other, cut = await read(uid, body.other_id, body.fields_only)
        return {"items": compare(rows, other), "partial": partial or cut}
    if body.action == "study":
        return {"items": study(rows), "partial": partial}
    return {"items": rows, "csv": spreadsheet(rows), "partial": partial}
