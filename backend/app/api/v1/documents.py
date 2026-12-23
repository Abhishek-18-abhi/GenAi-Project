"""Owner-scoped uploads, processing controls and library."""

import asyncio
import hashlib
import hmac
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser
from ...schemas.requests import Rename, pdf_filename
from ...services.limits import limit
from ...services.pdf_parser import inspect_pdf, parse_range
from ...services.storage import storage
from ...services.usage_service import check, meter, usage
from ...workers.ingestion import (
    INDEXING_CANCELLED,
    PUBLIC_FAILURE_REASONS,
    dispatch,
    fail,
    step,
)

router = APIRouter(prefix="/documents")
PART = 3 * 1024**2


class Intent(BaseModel):
    name: str
    size: int = Field(gt=0, le=50 * 1024**2)
    checksum: str = Field(pattern="^[0-9a-f]{64}$")


def valid(name):
    try:
        return pdf_filename(name)
    except ValueError as exc:
        raise HTTPException(415, str(exc)) from None


async def capacity(s, uid, plan, size, exclude=None):
    row = await s.one(
        """WITH occupied AS (
    SELECT size_bytes,status IN ('processing','pending') busy FROM documents WHERE user_id=:uid
    UNION ALL SELECT size_bytes,true FROM upload_intents WHERE user_id=:uid AND expires_at>now()
    AND id IS DISTINCT FROM CAST(:exclude AS uuid))
    SELECT coalesce(sum(size_bytes),0) bytes,count(*) FILTER(WHERE busy) busy FROM occupied""",
        uid=uid,
        exclude=exclude,
    )
    if row["busy"] >= plan["upload_slots"]:
        raise HTTPException(429, "Wait for another upload to finish.")
    if row["bytes"] + size > plan["stored_mb"] * 1024**2:
        raise HTTPException(402, "Storage limit reached. Delete a PDF first.")


@router.get("")
async def library(u: CurrentUser, q: str = "") -> list[dict]:
    uid = u["id"]
    async with db(uid) as s:
        files = await s.rows(
            """SELECT d.id,d.filename,d.page_count,d.status,d.created_at,
        CASE WHEN d.status='failed' THEN d.error END AS error,
        coalesce(j.next_page-1,CASE WHEN d.status='ready' THEN d.page_count ELSE 0 END) AS processed,
        j.attempts,j.id IS NOT NULL AS managed,
        coalesce((j.state='pending' AND j.available_at<now()-interval '60 seconds')
          OR (j.state='processing' AND j.expires_at<now()),false) AS stalled
        FROM documents d LEFT JOIN ingestion_jobs j ON j.document_id=d.id AND j.user_id=d.user_id
        WHERE d.user_id=:uid AND (:q='' OR strpos(lower(d.filename),lower(:q))>0)
        ORDER BY d.created_at DESC""",
            uid=uid,
            q=q,
        )
    for file in files:
        if file["status"] == "failed" and file["error"] not in PUBLIC_FAILURE_REASONS:
            file["error"] = (
                "Indexing failed. Retry this PDF."
                if file["managed"]
                else "Indexing failed. Upload the original PDF again."
            )
    if any(d["managed"] and d["status"] in ("pending", "processing") for d in files):
        await dispatch(uid)
    return files


async def enqueue(uid, name, data, intent=None):
    digest = hashlib.sha256(data).hexdigest()
    try:
        pages = await asyncio.to_thread(inspect_pdf, data)
    except (RuntimeError, ValueError):
        raise HTTPException(422, "Invalid, empty or password-protected PDF.") from None
    did = uuid4()
    keys = dict(uid=uid, did=did)
    async with db() as s:
        plan = await usage(s, uid)
        check(plan, pages, len(data))
        await capacity(s, uid, plan, len(data), intent)
        if intent and not await s.one(
            """DELETE FROM upload_intents WHERE user_id=:uid AND id=:iid
        AND expires_at>now() AND checksum=:digest RETURNING id""",
            uid=uid,
            iid=intent,
            digest=digest,
        ):
            raise HTTPException(409, "Upload expired or checksum mismatch.")
        await meter(s, uid, plan["id"], 1, pages)
        await s.rows(
            """INSERT INTO documents(id,user_id,filename,storage_key,page_count,size_bytes,checksum)
        VALUES(:did,:uid,:name,:key,:pages,:size,:digest)""",
            **keys,
            name=name,
            key=str(did),
            pages=pages,
            size=len(data),
            digest=digest,
        )
        await s.rows(
            "INSERT INTO document_blobs(document_id,user_id,content) VALUES(:did,:uid,:data)",
            **keys,
            data=data,
        )
        await s.rows(
            "INSERT INTO ingestion_jobs(user_id,document_id,usage_id) VALUES(:uid,:did,:rid)",
            **keys,
            rid=plan["id"],
        )
    await dispatch(uid)
    return {"id": did, "status": "pending"}


@router.post("", status_code=202)
async def upload(file: UploadFile, u: CurrentUser) -> dict:
    await limit("upload-start", str(u["id"]), 8)
    name = valid(file.filename or "")
    if file.content_type not in ("application/pdf", "application/octet-stream"):
        raise HTTPException(415, "Choose a PDF.")
    async with db() as s:
        plan = await usage(s, u["id"])
        check(plan, 1, file.size or 0)
        await capacity(s, u["id"], plan, file.size or 0)
    data = await file.read(plan["max_mb"] * 1024**2 + 1)
    check(plan, 1, len(data))
    return await enqueue(u["id"], name, data)


def ticket(uid, iid):
    return hmac.digest(
        settings.jwt_secret.get_secret_value().encode(),
        f"upload:{uid}:{iid}".encode(),
        "sha256",
    ).hex()


@router.post("/uploads")
async def begin(body: Intent, u: CurrentUser):
    await limit("upload-start", str(u["id"]), 8)
    name = valid(body.name)
    uid, iid = u["id"], uuid4()
    async with db() as s:
        plan = await usage(s, uid)
        check(plan, 1, body.size)
        await s.rows("SELECT dm_cleanup()")
        await capacity(s, uid, plan, body.size)
        await s.rows(
            """INSERT INTO upload_intents(id,user_id,name,size_bytes,checksum,expires_at)
        VALUES(:iid,:uid,:name,:size,:checksum,now()+interval '20 minutes')""",
            iid=iid,
            uid=uid,
            name=name,
            size=body.size,
            checksum=body.checksum,
        )
    return {"id": iid, "ticket": ticket(uid, iid), "part_size": PART}


@router.post("/uploads/{iid}/{offset}")
async def append(iid: UUID, offset: int, request: Request, u: CurrentUser):
    uid = u["id"]
    if not hmac.compare_digest(
        ticket(uid, iid), request.headers.get("x-upload-ticket", "")
    ):
        raise HTTPException(403, "Invalid upload ticket.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > PART:
            raise HTTPException(413, "Upload part too large.")
        data.extend(chunk)
    if not data or (not offset and not data.startswith(b"%PDF-")):
        raise HTTPException(422, "Invalid upload part.")
    async with db() as s:
        row = await s.one(
            """UPDATE upload_intents SET content=content||CAST(:data AS bytea)
        WHERE user_id=:uid AND id=:iid AND expires_at>now() AND octet_length(content)=:offset
        AND :length=least(:part,size_bytes-:offset) RETURNING octet_length(content) AS received""",
            uid=uid,
            iid=iid,
            data=bytes(data),
            offset=offset,
            length=len(data),
            part=PART,
        )
        if not row:
            raise HTTPException(409, "Upload expired or incorrect part size or offset.")
        return row


@router.post("/uploads/{iid}", status_code=202)
async def finish(iid: UUID, u: CurrentUser):
    async with db() as s:
        row = await s.one(
            """SELECT name,content,checksum FROM upload_intents WHERE user_id=:uid AND id=:iid
        AND expires_at>now() AND octet_length(content)=size_bytes""",
            uid=u["id"],
            iid=iid,
        )
    if not row or hashlib.sha256(row["content"]).hexdigest() != row["checksum"]:
        raise HTTPException(409, "Incomplete or damaged upload.")
    return await enqueue(u["id"], row["name"], row["content"], iid)


@router.delete("/uploads/{iid}")
async def abort(iid: UUID, u: CurrentUser):
    async with db() as s:
        await s.rows(
            "DELETE FROM upload_intents WHERE user_id=:uid AND id=:iid",
            uid=u["id"],
            iid=iid,
        )
    return {"ok": True}


@router.post("/{did}/resume")
async def resume(did: UUID, u: CurrentUser):
    # Bounded recovery for a lost notification. The transaction still owns the lease.
    await limit("resume", str(u["id"]), 10)
    await step(u["id"], did)
    await dispatch(u["id"])
    return {"ok": True}


@router.post("/{did}/cancel")
async def cancel(did: UUID, u: CurrentUser):
    async with db() as s:
        job = await s.one(
            """SELECT * FROM ingestion_jobs WHERE user_id=:uid AND document_id=:did
        AND state IN ('pending','processing') FOR UPDATE""",
            uid=u["id"],
            did=did,
        )
        if not job:
            raise HTTPException(409, "Job is no longer running.")
        await fail(s, job, INDEXING_CANCELLED)
    return {"ok": True}


@router.post("/{did}/retry", status_code=202)
async def retry(did: UUID, u: CurrentUser):
    uid = u["id"]
    keys = dict(uid=uid, did=did)
    await limit("retry", str(uid), 5)
    async with db() as s:
        plan = await usage(s, uid)
        row = await s.one(
            """SELECT d.page_count,d.size_bytes FROM documents d JOIN ingestion_jobs j
        ON j.document_id=d.id AND j.user_id=d.user_id WHERE d.user_id=:uid AND d.id=:did AND j.state='failed'
        FOR UPDATE OF j""",
            **keys,
        )
        if not row:
            raise HTTPException(409, "This job cannot be retried.")
        check(plan, row["page_count"], row["size_bytes"])
        await capacity(s, uid, plan, 0)
        await meter(s, uid, plan["id"], 1, row["page_count"])
        await s.rows(
            """UPDATE ingestion_jobs SET state='pending',usage_id=:rid,attempts=0,available_at=now(),
        notified_at=NULL,updated_at=now() WHERE user_id=:uid AND document_id=:did""",
            **keys,
            rid=plan["id"],
        )
        await s.rows(
            "UPDATE documents SET status='pending',error=NULL WHERE user_id=:uid AND id=:did",
            **keys,
        )
    await dispatch(uid)
    return {"status": "pending"}


@router.get("/{did}/pages/{number}")
async def page_view(
    did: UUID,
    number: int,
    u: CurrentUser,
    chunk_id: UUID | None = None,
    offset: int = Query(0, ge=0, le=80000),
    length: int = Query(360, ge=1, le=900),
    format: Literal["image", "pdf"] = "image",
):
    """Only render stored owner data. The browser never supplies annotation text."""
    uid = u["id"]
    await limit("page-view", str(uid), 30)
    async with db(uid) as s:
        doc = await s.one(
            """SELECT d.page_count,b.content FROM documents d LEFT JOIN document_blobs b
          ON b.document_id=d.id AND b.user_id=d.user_id
          WHERE d.id=:did AND d.user_id=:uid AND d.status='ready' AND :num BETWEEN 1 AND d.page_count""",
            did=did,
            uid=uid,
            num=number,
        )
        if not doc:
            raise HTTPException(404, "Page unavailable.")
        excerpt = ""
        if chunk_id:
            row = await s.one(
                """SELECT content FROM chunks WHERE user_id=:uid AND document_id=:did
            AND id=:cid AND page_start=:num""",
                uid=uid,
                did=did,
                cid=chunk_id,
                num=number,
            )
            if not row:
                raise HTTPException(404, "Passage unavailable.")
            excerpt = row["content"][offset : offset + length]
            if not excerpt:
                raise HTTPException(404, "Passage unavailable.")
    try:
        data = doc["content"] or await asyncio.to_thread(storage.read, did)
        output, marked = await asyncio.to_thread(
            parse_range, data, number, 0, {"excerpt": excerpt, "pdf": format == "pdf"}
        )
    except (OSError, ValueError):
        raise HTTPException(
            422, "This PDF page could not be rendered safely."
        ) from None
    return Response(
        output,
        media_type="application/pdf" if format == "pdf" else "image/jpeg",
        headers={
            "X-Page-Count": str(doc["page_count"]),
            "X-Highlighted": "1" if marked else "0",
            "Content-Disposition": f'inline; filename="page-{number}.{"pdf" if format == "pdf" else "jpg"}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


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
        job = await s.one(
            "SELECT * FROM ingestion_jobs WHERE user_id=:uid AND document_id=:did FOR UPDATE",
            uid=u["id"],
            did=did,
        )
        if job:
            await fail(s, job, "Deleted.")
        row = await s.one(
            "DELETE FROM documents WHERE id=:did AND user_id=:uid RETURNING id",
            did=did,
            uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Document unavailable.")
    await asyncio.to_thread(storage.delete, did)
    return {"ok": True}
