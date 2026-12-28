"""Phase 6 productivity endpoints: dashboard, search, folders, annotations, notifications, profile, saved answers."""

import base64
import json
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field, StringConstraints

from ...core.database import db
from ...core.security import CurrentUser
from ...services.limits import limit
from ...services.usage_service import usage
from .security import _log_security_event

router = APIRouter()

MAX_AVATAR_BYTES = 102400
MAX_PREFERENCES_BYTES = 4096

_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "academic",
        (
            "paper",
            "thesis",
            "dissertation",
            "journal",
            "syllabus",
            "lecture",
            "textbook",
            "chapter",
            "exam",
            "homework",
            "assignment",
            "research",
            "study",
            "university",
            "course",
            "notes",
            "arxiv",
        ),
    ),
    (
        "finance",
        (
            "invoice",
            "receipt",
            "tax",
            "budget",
            "balance",
            "ledger",
            "statement",
            "financial",
            "finance",
            "earnings",
            "payroll",
            "salary",
            "expense",
            "audit",
            "billing",
            "bank",
            "10k",
            "10q",
            "pnl",
            "profit",
            "revenue",
        ),
    ),
    (
        "legal",
        (
            "contract",
            "agreement",
            "nda",
            "terms",
            "policy",
            "license",
            "lease",
            "patent",
            "legal",
            "statute",
            "bylaws",
            "compliance",
            "gdpr",
            "liability",
            "clause",
            "settlement",
            "mou",
            "msa",
        ),
    ),
    (
        "technical",
        (
            "manual",
            "spec",
            "specification",
            "architecture",
            "api",
            "sdk",
            "docs",
            "documentation",
            "guide",
            "reference",
            "datasheet",
            "schematic",
            "engineering",
            "rfc",
            "runbook",
            "playbook",
            "handbook",
            "tutorial",
            "whitepaper",
            "technical",
            "design",
        ),
    ),
    (
        "report",
        (
            "report",
            "summary",
            "brief",
            "proposal",
            "memo",
            "quarterly",
            "annual",
            "monthly",
            "review",
            "analysis",
            "forecast",
            "minutes",
            "deck",
            "presentation",
            "slides",
            "kpi",
            "metrics",
            "survey",
            "benchmark",
        ),
    ),
    (
        "personal",
        (
            "resume",
            "cv",
            "passport",
            "visa",
            "ticket",
            "itinerary",
            "booking",
            "medical",
            "prescription",
            "certificate",
            "insurance",
            "letter",
            "travel",
            "personal",
            "id",
            "application",
        ),
    ),
)


def classify_document(filename: str) -> str:
    """Deterministic zero-AI keyword classifier for PDF filenames."""
    stem = filename.rsplit(".", 1)[0] if filename.lower().endswith(".pdf") else filename
    tokens = set(re.findall(r"[a-z0-9]+", stem.lower()))
    if not tokens:
        return "general"
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(kw in tokens for kw in keywords):
            return category
    return "general"


def validate_avatar(data: bytes) -> str:
    """Validate image magic bytes and size limit without trusting Content-Type."""
    if not data:
        raise ValueError("Avatar image is empty.")
    if len(data) > MAX_AVATAR_BYTES:
        raise ValueError("Avatar must be 100 KB or smaller.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        raise ValueError("Avatar must be a PNG, JPEG, or WebP image.")
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _clean_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or not cleaned.isprintable():
        raise HTTPException(422, "Choose a readable name.")
    return cleaned


def _validate_preferences(prefs: dict) -> str:
    try:
        encoded = json.dumps(prefs, allow_nan=False)
    except (TypeError, ValueError):
        raise HTTPException(422, "Preferences must be valid JSON.") from None
    if len(encoded.encode("utf-8")) > MAX_PREFERENCES_BYTES:
        raise HTTPException(422, "Preferences exceed 4 KB limit.")
    return encoded


async def _ensure_folder(s, uid: UUID, folder_id: UUID, kind: str) -> dict:
    row = await s.one(
        "SELECT id, parent_id, kind FROM folders WHERE id=:fid AND user_id=:uid",
        fid=folder_id,
        uid=uid,
    )
    if not row:
        raise HTTPException(404, "Folder unavailable.")
    if row["kind"] != kind:
        raise HTTPException(422, "Folder type does not match.")
    return row


class FolderCreate(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    kind: Literal["document", "chat"]
    parent_id: UUID | None = None


class FolderUpdate(BaseModel):
    name: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
        ]
        | None
    ) = None
    parent_id: UUID | None = None


class AnnotationCreate(BaseModel):
    document_id: UUID
    page_number: int = Field(ge=1)
    kind: Literal["note", "bookmark", "saved_passage"]
    content: str = Field(default="", max_length=4000)
    quote: str = Field(default="", max_length=2000)


class ProfileUpdate(BaseModel):
    name: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
        ]
        | None
    ) = None
    preferences: dict | None = None


class MessageUpdate(BaseModel):
    is_saved: bool | None = None
    feedback: Literal["up", "down"] | None = None


# The explicit audience filter also applies to admins viewing their own inbox.
_ACTIVE_NOTICES = """SELECT a.id,a.title,a.body,a.publish_at AS created_at,r.read_at
    FROM public.announcements a LEFT JOIN public.announcement_reads r
    ON r.announcement_id=a.id AND r.user_id=:uid
    WHERE NOT a.archived AND a.publish_at<=now()
    AND (a.expires_at IS NULL OR a.expires_at>now())
    AND a.audience IN ('All',(SELECT public.dm_notice_audience()))"""


@router.get("/dashboard")
async def dashboard(u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        stats = await s.one(
            f"""SELECT
                (SELECT count(*) FROM documents WHERE user_id=:uid AND deleted_at IS NULL)::int AS documents,
                (SELECT coalesce(sum(page_count), 0) FROM documents WHERE user_id=:uid AND deleted_at IS NULL)::int AS pages,
                (SELECT count(*) FROM messages WHERE user_id=:uid AND role='user')::int AS questions,
                (SELECT coalesce(sum(size_bytes), 0) FROM documents WHERE user_id=:uid)::bigint AS storage_bytes,
                (SELECT count(*) FROM documents WHERE user_id=:uid AND deleted_at IS NULL AND is_favorite=true)::int AS favorites,
                (SELECT count(*) FROM documents WHERE user_id=:uid AND deleted_at IS NOT NULL)::int AS trashed,
                (SELECT count(*) FROM notifications WHERE user_id=:uid AND read_at IS NULL)::int +
                (SELECT count(*) FROM ({_ACTIVE_NOTICES}) a WHERE read_at IS NULL)::int AS unread_notifications""",
            uid=uid,
        )
        plan = await usage(s, uid)
        recent_documents = await s.rows(
            """SELECT id, filename, page_count, status, category, tags, is_favorite,
                folder_id, last_opened_at, last_page, size_bytes, created_at
            FROM documents WHERE user_id=:uid AND deleted_at IS NULL
            ORDER BY coalesce(last_opened_at, created_at) DESC, created_at DESC LIMIT 6""",
            uid=uid,
        )
        recent_conversations = await s.rows(
            """SELECT id, document_id, title, folder_id, is_pinned, updated_at
            FROM conversations WHERE user_id=:uid
            ORDER BY is_pinned DESC, updated_at DESC LIMIT 6""",
            uid=uid,
        )
        continue_reading = await s.one(
            """SELECT id, filename, page_count, status, category, tags, is_favorite,
                folder_id, last_opened_at, last_page, size_bytes, created_at
            FROM documents
            WHERE user_id=:uid AND deleted_at IS NULL AND status='ready' AND last_opened_at IS NOT NULL
            ORDER BY last_opened_at DESC LIMIT 1""",
            uid=uid,
        )
        favorites = await s.rows(
            """SELECT id, filename, page_count, status, category, tags, is_favorite,
                folder_id, last_opened_at, last_page, size_bytes, created_at
            FROM documents
            WHERE user_id=:uid AND deleted_at IS NULL AND is_favorite=true
            ORDER BY coalesce(last_opened_at, created_at) DESC, created_at DESC LIMIT 8""",
            uid=uid,
        )
    greeting_name = (
        (u.get("name") or "").strip()
        or (u.get("email") or "").split("@")[0]
        or "there"
    )
    return {
        "greeting_name": greeting_name,
        "stats": stats,
        "usage": plan,
        "recent_documents": recent_documents,
        "recent_conversations": recent_conversations,
        "continue_reading": continue_reading or None,
        "favorites": favorites,
    }


@router.get("/search")
async def global_search(
    u: CurrentUser, q: str = Query("", max_length=120)
) -> dict:
    term = q.strip()
    if not term:
        return {"documents": [], "conversations": [], "folders": [], "annotations": []}
    uid = u["id"]
    async with db(uid) as s:
        docs = await s.rows(
            """SELECT id, filename, page_count, status, category, tags, is_favorite,
                folder_id, last_opened_at, last_page, created_at
            FROM documents
            WHERE user_id=:uid AND deleted_at IS NULL
                AND (strpos(lower(filename), lower(:q)) > 0
                    OR strpos(lower(coalesce(category, '')), lower(:q)) > 0
                    OR EXISTS (SELECT 1 FROM unnest(tags) t WHERE strpos(lower(t), lower(:q)) > 0))
            ORDER BY coalesce(last_opened_at, created_at) DESC LIMIT 20""",
            uid=uid,
            q=term,
        )
        convs = await s.rows(
            """SELECT id, document_id, title, folder_id, is_pinned, updated_at
            FROM conversations
            WHERE user_id=:uid AND strpos(lower(coalesce(title, '')), lower(:q)) > 0
            ORDER BY is_pinned DESC, updated_at DESC LIMIT 20""",
            uid=uid,
            q=term,
        )
        folders = await s.rows(
            """SELECT id, name, kind, parent_id, created_at
            FROM folders
            WHERE user_id=:uid AND strpos(lower(name), lower(:q)) > 0
            ORDER BY name ASC LIMIT 20""",
            uid=uid,
            q=term,
        )
        annotations = await s.rows(
            """SELECT a.id, a.document_id, d.filename, a.page_number, a.kind, a.content, a.quote, a.created_at
            FROM annotations a
            JOIN documents d ON d.id=a.document_id AND d.user_id=a.user_id
            WHERE a.user_id=:uid AND d.deleted_at IS NULL
                AND (strpos(lower(a.content), lower(:q)) > 0
                    OR strpos(lower(a.quote), lower(:q)) > 0)
            ORDER BY a.created_at DESC LIMIT 20""",
            uid=uid,
            q=term,
        )
    return {
        "documents": docs,
        "conversations": convs,
        "folders": folders,
        "annotations": annotations,
    }


@router.get("/folders")
async def list_folders(
    u: CurrentUser, kind: Literal["document", "chat"] | None = None
) -> list[dict]:
    uid = u["id"]
    async with db(uid) as s:
        if kind:
            return await s.rows(
                """SELECT id, parent_id, kind, name, created_at
                FROM folders WHERE user_id=:uid AND kind=:kind
                ORDER BY lower(name) ASC, created_at ASC""",
                uid=uid,
                kind=kind,
            )
        return await s.rows(
            """SELECT id, parent_id, kind, name, created_at
            FROM folders WHERE user_id=:uid
            ORDER BY kind ASC, lower(name) ASC, created_at ASC""",
            uid=uid,
        )


@router.post("/folders", status_code=201)
async def create_folder(body: FolderCreate, u: CurrentUser) -> dict:
    uid = u["id"]
    name = _clean_name(body.name)
    async with db(uid) as s:
        if body.parent_id is not None:
            await _ensure_folder(s, uid, body.parent_id, body.kind)
        return await s.one(
            """INSERT INTO folders(user_id, parent_id, kind, name)
            VALUES(:uid, :parent_id, :kind, :name)
            RETURNING id, parent_id, kind, name, created_at""",
            uid=uid,
            parent_id=body.parent_id,
            kind=body.kind,
            name=name,
        )


@router.patch("/folders/{fid}")
async def update_folder(fid: UUID, body: FolderUpdate, u: CurrentUser) -> dict:
    uid = u["id"]
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "No folder changes provided.")
    async with db(uid) as s:
        current = await s.one(
            "SELECT id, parent_id, kind, name FROM folders WHERE id=:fid AND user_id=:uid",
            fid=fid,
            uid=uid,
        )
        if not current:
            raise HTTPException(404, "Folder unavailable.")
        updates: list[str] = []
        params: dict = {"fid": fid, "uid": uid}
        if "name" in fields:
            if body.name is None:
                raise HTTPException(422, "Folder name cannot be empty.")
            updates.append("name=:name")
            params["name"] = _clean_name(body.name)
        if "parent_id" in fields:
            if body.parent_id is not None:
                if body.parent_id == fid:
                    raise HTTPException(422, "A folder cannot be its own parent.")
                target = await _ensure_folder(s, uid, body.parent_id, current["kind"])
                cursor = target["parent_id"]
                seen = {fid, body.parent_id}
                while cursor is not None:
                    if cursor in seen:
                        raise HTTPException(422, "Cannot move a folder into its descendant.")
                    seen.add(cursor)
                    parent_row = await s.one(
                        "SELECT parent_id FROM folders WHERE id=:pid AND user_id=:uid",
                        pid=cursor,
                        uid=uid,
                    )
                    cursor = parent_row.get("parent_id") if parent_row else None
            updates.append("parent_id=:parent_id")
            params["parent_id"] = body.parent_id
        return await s.one(
            f"UPDATE folders SET {', '.join(updates)} WHERE id=:fid AND user_id=:uid "
            "RETURNING id, parent_id, kind, name, created_at",
            **params,
        )


@router.delete("/folders/{fid}")
async def delete_folder(fid: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        deleted = await s.one(
            "DELETE FROM folders WHERE id=:fid AND user_id=:uid RETURNING id",
            fid=fid,
            uid=u["id"],
        )
        if not deleted:
            raise HTTPException(404, "Folder unavailable.")
    return {"ok": True}


@router.get("/annotations")
async def list_annotations(
    u: CurrentUser, document_id: UUID | None = None
) -> list[dict]:
    uid = u["id"]
    async with db(uid) as s:
        if document_id is not None:
            return await s.rows(
                """SELECT id, document_id, page_number, kind, content, quote, created_at
                FROM annotations WHERE user_id=:uid AND document_id=:did
                ORDER BY page_number ASC, created_at DESC""",
                uid=uid,
                did=document_id,
            )
        return await s.rows(
            """SELECT a.id, a.document_id, d.filename, a.page_number, a.kind, a.content, a.quote, a.created_at
            FROM annotations a
            JOIN documents d ON d.id=a.document_id AND d.user_id=a.user_id
            WHERE a.user_id=:uid AND d.deleted_at IS NULL
            ORDER BY a.created_at DESC LIMIT 200""",
            uid=uid,
        )


@router.post("/annotations", status_code=201)
async def create_annotation(body: AnnotationCreate, u: CurrentUser) -> dict:
    uid = u["id"]
    async with db(uid) as s:
        doc = await s.one(
            """SELECT id, page_count FROM documents
            WHERE id=:did AND user_id=:uid AND deleted_at IS NULL""",
            did=body.document_id,
            uid=uid,
        )
        if not doc:
            raise HTTPException(404, "Document unavailable.")
        if doc["page_count"] is not None and body.page_number > doc["page_count"]:
            raise HTTPException(422, "Page number exceeds document length.")
        return await s.one(
            """INSERT INTO annotations(user_id, document_id, page_number, kind, content, quote)
            VALUES(:uid, :did, :page, :kind, :content, :quote)
            RETURNING id, document_id, page_number, kind, content, quote, created_at""",
            uid=uid,
            did=body.document_id,
            page=body.page_number,
            kind=body.kind,
            content=body.content.strip(),
            quote=body.quote.strip(),
        )


@router.delete("/annotations/{aid}")
async def delete_annotation(aid: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        deleted = await s.one(
            "DELETE FROM annotations WHERE id=:aid AND user_id=:uid RETURNING id",
            aid=aid,
            uid=u["id"],
        )
        if not deleted:
            raise HTTPException(404, "Annotation unavailable.")
    return {"ok": True}


@router.get("/notifications")
async def list_notifications(u: CurrentUser) -> list[dict]:
    async with db(u["id"]) as s:
        return await s.rows(
            f"""SELECT * FROM (
                SELECT id, kind, title, body, read_at, created_at FROM notifications WHERE user_id=:uid
                UNION ALL
                SELECT id, 'announcement', title, body, read_at, created_at FROM ({_ACTIVE_NOTICES}) a
            ) n ORDER BY (read_at IS NULL) DESC, created_at DESC, id DESC LIMIT 50""",
            uid=u["id"],
        )


@router.patch("/notifications/{nid}/read")
async def mark_notification_read(nid: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE notifications SET read_at=coalesce(read_at, now())
            WHERE id=:nid AND user_id=:uid
            RETURNING id, kind, title, body, read_at, created_at""",
            nid=nid,
            uid=u["id"],
        )
        if not row:
            await s.rows(
                f"""INSERT INTO public.announcement_reads(user_id,announcement_id)
                SELECT :uid,id FROM ({_ACTIVE_NOTICES}) a WHERE id=:nid AND read_at IS NULL
                ON CONFLICT DO NOTHING""", uid=u["id"], nid=nid,
            )
            row = await s.one(
                f"""SELECT *, 'announcement' AS kind FROM ({_ACTIVE_NOTICES}) a WHERE id=:nid""",
                uid=u["id"], nid=nid,
            )
        if not row:
            raise HTTPException(404, "Notification unavailable.")
        return row


@router.post("/notifications/read-all")
async def mark_all_notifications_read(u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        rows = await s.rows(
            """UPDATE notifications SET read_at=now()
            WHERE user_id=:uid AND read_at IS NULL RETURNING id""",
            uid=u["id"],
        )
        receipts = await s.rows(
            f"""INSERT INTO public.announcement_reads(user_id,announcement_id)
            SELECT :uid,id FROM ({_ACTIVE_NOTICES}) a WHERE read_at IS NULL
            ON CONFLICT DO NOTHING RETURNING announcement_id""", uid=u["id"],
        )
    return {"ok": True, "updated": len(rows) + len(receipts)}


@router.patch("/profile")
async def update_profile(body: ProfileUpdate, u: CurrentUser) -> dict:
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "No profile changes provided.")
    updates: list[str] = []
    params: dict = {"uid": u["id"]}
    if "name" in fields:
        if body.name is None:
            raise HTTPException(422, "Name cannot be empty.")
        updates.append("name=:name")
        params["name"] = _clean_name(body.name)
    if "preferences" in fields:
        if body.preferences is None:
            raise HTTPException(422, "Preferences must be a JSON object.")
        updates.append("preferences=CAST(:prefs AS jsonb)")
        params["prefs"] = _validate_preferences(body.preferences)
    async with db(u["id"]) as s:
        row = await s.one(
            f"UPDATE users SET {', '.join(updates)} WHERE id=:uid "
            "RETURNING id, email, role, name, preferences, avatar_data",
            **params,
        )
        if not row:
            raise HTTPException(404, "Account unavailable.")
        if "name" in fields:
            await _log_security_event(
                s, u["id"], "profile.updated", "Your display name was updated.",
                notice="Profile updated",
            )
        return row


@router.post("/profile/avatar")
async def upload_avatar(file: UploadFile, u: CurrentUser) -> dict:
    await limit("avatar-upload", str(u["id"]), 10)
    data = await file.read(MAX_AVATAR_BYTES + 1)
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(413, "Avatar must be 100 KB or smaller.")
    try:
        avatar_url = validate_avatar(data)
    except ValueError as exc:
        raise HTTPException(415, str(exc)) from None
    async with db(u["id"]) as s:
        row = await s.one(
            "UPDATE users SET avatar_data=:avatar WHERE id=:uid RETURNING avatar_data",
            uid=u["id"],
            avatar=avatar_url,
        )
        if not row:
            raise HTTPException(404, "Account unavailable.")
        return row


@router.delete("/profile/avatar")
async def delete_avatar(u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        await s.rows("UPDATE users SET avatar_data=NULL WHERE id=:uid", uid=u["id"])
    return {"ok": True}


@router.get("/messages/saved")
async def saved_messages(u: CurrentUser) -> list[dict]:
    async with db(u["id"]) as s:
        return await s.rows(
            """SELECT m.id, m.conversation_id, c.title AS conversation_title, c.document_id,
                m.content, m.citations, m.feedback, m.latency_ms, m.created_at
            FROM messages m
            JOIN conversations c ON c.id=m.conversation_id AND c.user_id=m.user_id
            WHERE m.user_id=:uid AND m.role='assistant' AND m.is_saved=true
            ORDER BY m.created_at DESC LIMIT 100""",
            uid=u["id"],
        )


@router.patch("/messages/{mid}")
async def update_message(mid: UUID, body: MessageUpdate, u: CurrentUser) -> dict:
    fields = body.model_fields_set
    if not fields:
        raise HTTPException(422, "No message changes provided.")
    updates: list[str] = []
    params: dict = {"mid": mid, "uid": u["id"]}
    if "is_saved" in fields:
        if body.is_saved is None:
            raise HTTPException(422, "is_saved must be a boolean.")
        updates.append("is_saved=:is_saved")
        params["is_saved"] = body.is_saved
    if "feedback" in fields:
        updates.append("feedback=:feedback")
        params["feedback"] = body.feedback
    async with db(u["id"]) as s:
        row = await s.one(
            f"UPDATE messages SET {', '.join(updates)} WHERE id=:mid AND user_id=:uid "
            "RETURNING id, is_saved, feedback",
            **params,
        )
        if not row:
            raise HTTPException(404, "Message unavailable.")
        return row
