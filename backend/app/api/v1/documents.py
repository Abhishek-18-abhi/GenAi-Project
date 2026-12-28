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
from ...core.operations import alert
from ...core.security import CurrentUser
from ...schemas.requests import DocumentUpdate, pdf_filename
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
from .productivity import _ensure_folder, classify_document

router = APIRouter(prefix="/documents")
PART = 3 * 1024**2
_DOC_SORTS = {
    "newest": "d.created_at DESC",
    "oldest": "d.created_at ASC",
    "name": "lower(d.filename) ASC, d.created_at DESC",
    "pages": "coalesce(d.page_count, 0) DESC, d.created_at DESC",
    "opened": "coalesce(d.last_opened_at, d.created_at) DESC",
}


class BulkAction(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=50)
    action: Literal["favorite", "unfavorite", "move", "trash", "restore", "delete"]
    folder_id: UUID | None = None


class OpenDocument(BaseModel):
    last_page: int | None = Field(default=None, ge=1)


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
    if (row["bytes"] + size) * 5 >= plan["stored_mb"] * 1024**2 * 4:
        alert("account_storage_pressure")
    if row["bytes"] + size > plan["stored_mb"] * 1024**2:
        raise HTTPException(402, "Storage limit reached. Delete a PDF first.")


@router.get("")
async def library(
    u: CurrentUser,
    q: str = "",
    folder_id: UUID | None = None,
    tag: str | None = None,
    category: str | None = None,
    favorites: bool = False,
    recent: bool = False,
    trashed: bool = False,
    sort: Literal["newest", "oldest", "name", "pages", "opened"] = "newest",
) -> list[dict]:
    uid = u["id"]
    conditions = [
        "d.user_id=:uid",
        "(:q='' OR strpos(lower(d.filename),lower(:q))>0)",
        "d.deleted_at IS NOT NULL" if trashed else "d.deleted_at IS NULL",
    ]
    params: dict = {"uid": uid, "q": q}
    if folder_id is not None:
        conditions.append("d.folder_id=:folder_id")
        params["folder_id"] = folder_id
    if tag and tag.strip():
        conditions.append(":tag = ANY(d.tags)")
        params["tag"] = tag.strip()
    if category and category.strip():
        conditions.append("lower(d.category)=lower(:category)")
        params["category"] = category.strip()
    if favorites:
        conditions.append("d.is_favorite=true")
    if recent:
        conditions.append("d.last_opened_at IS NOT NULL")
    order = (
        "d.last_opened_at DESC"
        if recent and sort == "newest"
        else _DOC_SORTS.get(sort, _DOC_SORTS["newest"])
    )
    where_sql = " AND ".join(conditions)
    async with db(uid) as s:
        # Apply inactivity preferences only to this library. Trash stays recoverable.
        await s.rows(
            """UPDATE documents d SET deleted_at=now()
               FROM users u WHERE u.id=:uid AND d.user_id=u.id AND d.deleted_at IS NULL
               AND u.retention_days BETWEEN 7 AND 3650 AND d.status IN ('ready','failed')
               AND greatest(d.created_at,d.last_opened_at)<now()-make_interval(days=>u.retention_days)
               RETURNING d.id""",
            uid=uid,
        )
        files = await s.rows(
            f"""SELECT d.id,d.filename,d.page_count,d.status,d.created_at,
        d.folder_id,d.tags,d.category,d.is_favorite,d.last_opened_at,d.last_page,
        d.size_bytes,d.checksum,d.deleted_at,d.source_format,
        (d.source_format <> 'pdf' AND d.status='ready' AND NOT EXISTS (
          SELECT 1 FROM chunks c WHERE c.user_id=d.user_id AND c.document_id=d.id
        )) AS needs_index,
        CASE WHEN d.status='failed' THEN d.error END AS error,
        coalesce(j.next_page-1,CASE WHEN d.status='ready' THEN d.page_count ELSE 0 END) AS processed,
        j.attempts,j.id IS NOT NULL AS managed,
        coalesce((j.state='pending' AND j.available_at<now()-interval '60 seconds')
          OR (j.state='processing' AND j.expires_at<now()),false) AS stalled
        FROM documents d LEFT JOIN ingestion_jobs j ON j.document_id=d.id AND j.user_id=d.user_id
        WHERE {where_sql}
        ORDER BY {order}""",
            **params,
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
    category = classify_document(name)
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
        dup = await s.one(
            """SELECT id,filename FROM documents
            WHERE user_id=:uid AND checksum=:digest AND deleted_at IS NULL
            ORDER BY created_at DESC LIMIT 1""",
            uid=uid,
            digest=digest,
        )
        await meter(s, uid, plan["id"], 1, pages)
        await s.rows(
            """INSERT INTO documents(id,user_id,filename,storage_key,page_count,size_bytes,checksum,category)
        VALUES(:did,:uid,:name,:key,:pages,:size,:digest,:category)""",
            **keys,
            name=name,
            key=str(did),
            pages=pages,
            size=len(data),
            digest=digest,
            category=category,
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
    result = {"id": did, "status": "pending"}
    if dup:
        result["duplicate_of"] = {"id": dup["id"], "filename": dup["filename"]}
    return result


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
        ON j.document_id=d.id AND j.user_id=d.user_id WHERE d.user_id=:uid AND d.id=:did AND j.state='failed' AND d.deleted_at IS NULL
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
    format: Literal["image", "pdf", "thumbnail"] = "image",
):
    """Only render stored owner data. The browser never supplies annotation text."""
    uid = u["id"]
    if format == "thumbnail":
        if number != 1 or chunk_id:
            raise HTTPException(422, "Only first-page previews are available.")
        await limit("thumbnail", str(uid), 30)
    else:
        await limit("page-view", str(uid), 30)
    async with db(uid) as s:
        doc = await s.one(
            """SELECT d.page_count,b.content FROM documents d LEFT JOIN document_blobs b
          ON b.document_id=d.id AND b.user_id=d.user_id
          WHERE d.id=:did AND d.user_id=:uid AND d.status='ready' AND d.deleted_at IS NULL AND :num BETWEEN 1 AND d.page_count""",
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
            parse_range, data, number, 0, {"excerpt": excerpt, "pdf": format == "pdf", "thumbnail": format == "thumbnail"}
        )
    except (OSError, ValueError):
        raise HTTPException(
            422, "This PDF page could not be rendered safely."
        ) from None
    return Response(
        output,
        media_type="application/pdf" if format == "pdf" else "image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Page-Count": str(doc["page_count"]),
            "X-Highlighted": "1" if marked else "0",
            "Content-Disposition": f'inline; filename="page-{number}.{"pdf" if format == "pdf" else "jpg"}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/bulk")
async def bulk(body: BulkAction, u: CurrentUser) -> dict:
    uid = u["id"]
    ids = list(dict.fromkeys(body.ids))
    deleted_ids: list[UUID] = []
    async with db(uid) as s:
        if body.action == "move":
            if body.folder_id is not None:
                await _ensure_folder(s, uid, body.folder_id, "document")
            rows = await s.rows(
                """UPDATE documents SET folder_id=:folder_id
                WHERE user_id=:uid AND id=ANY(:ids) RETURNING id""",
                uid=uid,
                folder_id=body.folder_id,
                ids=ids,
            )
        elif body.action == "favorite":
            rows = await s.rows(
                """UPDATE documents SET is_favorite=true
                WHERE user_id=:uid AND id=ANY(:ids) AND deleted_at IS NULL RETURNING id""",
                uid=uid,
                ids=ids,
            )
        elif body.action == "unfavorite":
            rows = await s.rows(
                """UPDATE documents SET is_favorite=false
                WHERE user_id=:uid AND id=ANY(:ids) RETURNING id""",
                uid=uid,
                ids=ids,
            )
        elif body.action == "trash":
            rows = await s.rows(
                """UPDATE documents SET deleted_at=coalesce(deleted_at, now())
                WHERE user_id=:uid AND id=ANY(:ids) RETURNING id""",
                uid=uid,
                ids=ids,
            )
        elif body.action == "restore":
            rows = await s.rows(
                """UPDATE documents SET deleted_at=NULL, last_opened_at=now()
                WHERE user_id=:uid AND id=ANY(:ids) RETURNING id""",
                uid=uid,
                ids=ids,
            )
        else:
            jobs = await s.rows(
                """SELECT * FROM ingestion_jobs
                WHERE user_id=:uid AND document_id=ANY(:ids) FOR UPDATE""",
                uid=uid,
                ids=ids,
            )
            for job in jobs:
                await fail(s, job, "Deleted.")
            rows = await s.rows(
                "DELETE FROM documents WHERE user_id=:uid AND id=ANY(:ids) RETURNING id",
                uid=uid,
                ids=ids,
            )
            deleted_ids = [r["id"] for r in rows]
    for doc_id in deleted_ids:
        await asyncio.to_thread(storage.delete, doc_id)
    return {"ok": True, "action": body.action, "affected": len(rows)}


@router.post("/{did}/open")
async def mark_opened(
    did: UUID, u: CurrentUser, body: OpenDocument | None = None
) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        if body and body.last_page is not None:
            row = await s.one(
                """UPDATE documents
                SET last_opened_at=now(),
                    last_page=least(:page, greatest(coalesce(page_count, 1), 1))
                WHERE id=:did AND user_id=:uid AND deleted_at IS NULL
                RETURNING id, last_opened_at, last_page""",
                did=did,
                uid=uid,
                page=body.last_page,
            )
        else:
            row = await s.one(
                """UPDATE documents SET last_opened_at=now()
                WHERE id=:did AND user_id=:uid AND deleted_at IS NULL
                RETURNING id, last_opened_at, last_page""",
                did=did,
                uid=uid,
            )
        if not row:
            raise HTTPException(404, "Document unavailable.")
        return row


@router.post("/{did}/trash")
async def trash(did: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE documents SET deleted_at=coalesce(deleted_at, now())
            WHERE id=:did AND user_id=:uid
            RETURNING id, deleted_at""",
            did=did,
            uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Document unavailable.")
    return {**row, "retention_days": None}


@router.post("/{did}/restore")
async def restore(did: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE documents SET deleted_at=NULL, last_opened_at=now()
            WHERE id=:did AND user_id=:uid
            RETURNING id, deleted_at""",
            did=did,
            uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Document unavailable.")
    return row


@router.get("/{did}/search")
async def search_pages(
    did: UUID, u: CurrentUser, q: str = Query("", max_length=120)
) -> list[dict]:
    uid = u["id"]
    term = q.strip()
    async with db(uid) as s:
        if not await s.one(
            "SELECT id FROM documents WHERE id=:did AND user_id=:uid",
            did=did,
            uid=uid,
        ):
            raise HTTPException(404, "Document unavailable.")
        if not term:
            return []
        rows = await s.rows(
            """SELECT page_number, content FROM document_pages
            WHERE user_id=:uid AND document_id=:did
                AND strpos(lower(content), lower(:q)) > 0
            ORDER BY page_number ASC LIMIT 30""",
            uid=uid,
            did=did,
            q=term,
        )
    results: list[dict] = []
    lower_term = term.lower()
    for row in rows:
        content = row["content"] or ""
        idx = content.lower().find(lower_term)
        if idx < 0:
            snippet = content[:180].strip()
        else:
            start = max(0, idx - 70)
            end = min(len(content), idx + len(term) + 110)
            snippet = content[start:end].replace("\n", " ").strip()
            if start > 0:
                snippet = "…" + snippet
            if end < len(content):
                snippet = snippet + "…"
        results.append({"page_number": row["page_number"], "snippet": snippet})
    return results


@router.patch("/{did}")
async def rename(did: UUID, body: DocumentUpdate, u: CurrentUser) -> dict:
    uid = u["id"]
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "No document changes provided.")
    updates: list[str] = []
    params: dict = {"did": did, "uid": uid}
    async with db(uid) as s:
        if "filename" in fields:
            if body.filename is None:
                raise HTTPException(422, "Choose a PDF file.")
            updates.append("filename=:name")
            params["name"] = body.filename
        if "folder_id" in fields:
            if body.folder_id is not None:
                await _ensure_folder(s, uid, body.folder_id, "document")
            updates.append("folder_id=:folder_id")
            params["folder_id"] = body.folder_id
        if "tags" in fields:
            if body.tags is None:
                raise HTTPException(422, "Tags must be a list of strings.")
            updates.append("tags=:tags")
            params["tags"] = body.tags
        if "category" in fields:
            if body.category is not None and not body.category.isprintable():
                raise HTTPException(422, "Choose a valid category.")
            updates.append("category=:category")
            params["category"] = body.category.lower() if body.category else None
        if "is_favorite" in fields:
            if body.is_favorite is None:
                raise HTTPException(422, "is_favorite must be a boolean.")
            updates.append("is_favorite=:is_favorite")
            params["is_favorite"] = body.is_favorite
        if "last_page" in fields:
            if body.last_page is None:
                raise HTTPException(422, "last_page must be at least 1.")
            updates.append("last_page=:last_page")
            params["last_page"] = body.last_page
        row = await s.one(
            f"UPDATE documents SET {', '.join(updates)} WHERE id=:did AND user_id=:uid "
            "RETURNING id, filename, folder_id, tags, category, is_favorite, last_page, deleted_at",
            **params,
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
