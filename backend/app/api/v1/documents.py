"""Owner-checked document library."""

import asyncio
import os
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, UploadFile

from ...core.database import db
from ...core.security import CurrentUser
from ...schemas.requests import Rename
from ...services.pdf_parser import inspect_pdf
from ...services.storage import storage
from ...services.usage_service import check, meter, usage
from ...workers.ingestion import ingest

router = APIRouter(prefix="/documents")


@router.get("")
async def library(u: CurrentUser, q: str = "") -> list[dict]:
    async with db() as s:
        return await s.rows(
            """SELECT id,filename,page_count,status,error,created_at FROM documents
        WHERE user_id=:uid AND strpos(lower(filename),lower(:q))>0 ORDER BY created_at DESC""",
            uid=u["id"],
            q=q,
        )


@router.post("", status_code=202)
async def upload(file: UploadFile, tasks: BackgroundTasks, u: CurrentUser) -> dict:
    uid, did = u["id"], uuid4()
    name = file.filename or ""
    if (
        not name.lower().endswith(".pdf")
        or len(name) > 180
        or not name.isprintable()
        or "/" in name
        or chr(92) in name
        or file.content_type not in ("application/pdf", "application/octet-stream")
    ):
        raise HTTPException(415, "Choose a PDF file.")
    async with db() as s:
        plan = await usage(s, uid)
        check(plan, 1, file.size or 0)
    data = await file.read(plan["max_mb"] * 1024**2 + 1)
    check(plan, 1, len(data))
    try:
        pages = await asyncio.to_thread(inspect_pdf, data)
    except (RuntimeError, ValueError):
        raise HTTPException(422, "Invalid, empty or password-protected PDF.") from None
    try:
        async with db() as s:
            plan = await usage(s, uid)
            check(plan, pages, len(data))
            await meter(s, uid, plan["id"], 1, pages)
            await s.rows(
                """INSERT INTO documents(id,user_id,filename,storage_key,page_count)
            VALUES(:did,:uid,:name,:key,:pages)""",
                uid=uid,
                did=did,
                name=name,
                key=str(did),
                pages=pages,
            )
            if os.getenv("VERCEL"):
                await s.rows(
                    "INSERT INTO document_blobs(document_id,user_id,content) VALUES(:did,:uid,:data)",
                    did=did,
                    uid=uid,
                    data=data,
                )
            else:
                await asyncio.to_thread(storage.put, did, data)
    except BaseException:
        storage.delete(did)
        raise
    if os.getenv("VERCEL"):
        # Finish before the function can be frozen.
        await ingest(uid, did, plan["id"], data)
        async with db() as s:
            return await s.one(
                "SELECT id,status,error FROM documents WHERE id=:did AND user_id=:uid",
                did=did,
                uid=uid,
            )
    tasks.add_task(ingest, uid, did, plan["id"])
    return {"id": did, "status": "pending"}


@router.patch("/{did}")
async def rename(did: UUID, body: Rename, u: CurrentUser) -> dict:
    async with db() as s:
        row = await s.one(
            "UPDATE documents SET filename=:name WHERE id=:did AND user_id=:uid RETURNING filename",
            name=body.filename,
            did=did,
            uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Document unavailable.")
        return row


@router.delete("/{did}")
async def delete(did: UUID, u: CurrentUser) -> dict:
    async with db() as s:
        row = await s.one(
            "DELETE FROM documents WHERE id=:did AND user_id=:uid RETURNING id",
            did=did,
            uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Document unavailable.")
    await asyncio.to_thread(storage.delete, did)
    return {"ok": True}
