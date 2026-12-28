"""Phase 9: Advanced Workspace Collaboration, Support Tickets & Platform Administration.

Security invariant:
    Workspace ``admin`` role grants collaboration management ONLY inside that workspace.
    All ``/admin/*`` and platform-wide write endpoints strictly require ``u["role"] == "admin"``.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from ...core.admin_auth import effective_admin_role, require_admin_role
from ...core.database import db
from ...core.security import CurrentUser
from ...schemas.requests import Address
from . import auth

router = APIRouter()

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

# Proposed tier comparison matrix (read-only proposal — zero enforcement!)
SUBSCRIPTION_MATRIX_PROPOSAL: dict[str, Any] = {
    "status": "proposal_only",
    "enforced": False,
    "note": (
        "Proposed Free / Pro / Business feature matrix for planning only. "
        "No new paid restrictions or real payment charges are enforced."
    ),
    "tiers": [
        {
            "tier": "free",
            "label": "Free",
            "price_inr_monthly": 0,
            "proposed_limits": {
                "documents": 10,
                "pages_per_pdf": 100,
                "workspaces": 1,
                "workspace_members": 3,
                "multi_format_import": False,
                "priority_indexing": False,
                "branding": False,
                "audit_exports": False,
            },
        },
        {
            "tier": "pro",
            "label": "Pro",
            "price_inr_monthly": 2499,
            "proposed_limits": {
                "documents": 100,
                "pages_per_pdf": 300,
                "workspaces": 10,
                "workspace_members": 20,
                "multi_format_import": True,
                "priority_indexing": True,
                "branding": False,
                "audit_exports": False,
            },
        },
        {
            "tier": "business",
            "label": "Business",
            "price_inr_monthly": 20000,
            "proposed_limits": {
                "documents": 1000,
                "pages_per_pdf": None,
                "workspaces": 50,
                "workspace_members": 100,
                "multi_format_import": True,
                "priority_indexing": True,
                "branding": True,
                "audit_exports": True,
            },
        },
    ],
}

ALLOWED_PLATFORM_SETTING_KEYS = (
    "maintenance_mode",
    "announcement",
    "feature_flags",
    "max_upload_mb_override",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_platform_admin(u: dict, min_role: str = "viewer") -> None:
    """Strictly enforce platform-level administrator role (never workspace role)."""
    require_admin_role(u, min_role)


def _validate_hex_color(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not HEX_COLOR_RE.fullmatch(cleaned):
        raise ValueError("brand_color must be a valid #RRGGBB hex color.")
    return cleaned.upper()


async def _workspace_access(s, wid: UUID, uid: UUID) -> dict:
    """Return {is_owner, role, accepted} or raise 404."""
    row = await s.one(
        """SELECT w.id, w.owner_id,
                  (w.owner_id = :u) AS is_owner,
                  m.role AS member_role,
                  coalesce(m.accepted, false) AS accepted
           FROM public.workspaces w
           LEFT JOIN public.workspace_members m
                  ON m.workspace_id = w.id AND m.user_id = :u
                  AND (m.expires_at IS NULL OR m.expires_at>now())
           WHERE w.id = :w
             AND (w.owner_id = :u OR m.user_id = :u)""",
        w=wid,
        u=uid,
    )
    if not row:
        raise HTTPException(404, "Workspace unavailable.")
    if row["is_owner"]:
        return {"is_owner": True, "role": "owner", "accepted": True}
    if not row["accepted"]:
        raise HTTPException(403, "Accept the workspace invitation first.")
    return {
        "is_owner": False,
        "role": row["member_role"] or "viewer",
        "accepted": True,
    }


async def _log_ws_activity(
    s, wid: UUID, actor_id: UUID, action: str, details: dict[str, Any] | None = None
) -> None:
    await s.execute(
        text(
            """INSERT INTO public.workspace_activity (workspace_id, actor_id, action, details)
               VALUES (:w, :a, :act, CAST(:d AS jsonb))"""
        ),
        {
            "w": wid,
            "a": actor_id,
            "act": action,
            "d": json.dumps(details or {}),
        },
    )


async def _log_platform_audit(
    s, request: Request, actor_id: UUID, action: str, details: dict[str, Any]
) -> None:
    await s.execute(
        text(
            """INSERT INTO public.audit_logs (user_id, action, request_id, details)
               VALUES (:uid, :action, :request_id, CAST(:details AS jsonb))"""
        ),
        {
            "uid": actor_id,
            "action": action,
            "request_id": getattr(request.state, "request_id", None),
            "details": json.dumps(details),
        },
    )


def _clamp_days(days: int) -> int:
    if days < 1 or days > 365:
        raise HTTPException(422, "days must be between 1 and 365.")
    return days


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class WorkspaceSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    department: str | None = Field(default=None, max_length=120, pattern=r"^[^\x00]*$")
    brand_name: str | None = Field(default=None, max_length=120, pattern=r"^[^\x00]*$")
    brand_color: str | None = Field(default=None, max_length=16)

    @field_validator("brand_color")
    @classmethod
    def check_hex_color(cls, v: str | None) -> str | None:
        return _validate_hex_color(v)


class MemberRolePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    role: Literal["admin", "editor", "viewer"]


class DocumentApprovalPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["pending", "approved", "rejected"]


class WorkspaceTransferBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    new_owner_id: UUID = Field(strict=False)
    confirm: Literal["TRANSFER"]


class CommentCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")
    document_id: UUID | None = Field(default=None, strict=False)
    kind: Literal["comment", "note", "annotation"] = "comment"
    page_number: int | None = Field(default=None, ge=1, le=300)
    parent_id: UUID | None = Field(default=None, strict=False)
    mentions: list[str] = Field(default_factory=list, max_length=25)


class UserStatusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    suspended: bool
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class TempProPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    days: int = Field(ge=1, le=365)
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


TicketStatus = Literal["open", "in_progress", "awaiting_user", "resolved", "closed"]
Priority = Literal["low", "normal", "high", "urgent"]


class SupportBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TicketReply(SupportBody):
    message: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")


class TicketCreateBody(TicketReply):
    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]*$")
    category: Literal[
        "Account and login", "PDF upload", "AI answers", "Subscription",
        "Technical issue", "Feature request", "Other",
    ] = "Other"


class TicketAdminPatch(SupportBody):
    status: TicketStatus
    priority: Priority | None = None
    admin_note: str | None = Field(default=None, min_length=1, max_length=4000, pattern=r"^[^\x00]*$")


class AnnouncementBody(SupportBody):
    title: str = Field(min_length=1, max_length=140, pattern=r"^[^\x00]*$")
    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")
    audience: Literal["All", "Free", "Pro", "Business"]
    kind: Literal["general", "feature", "maintenance", "important", "subscription"]
    action: Literal["draft", "publish", "schedule"]
    publish_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None



class PlatformSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    maintenance_mode: bool | None = None
    announcement: str | None = Field(
        default=None, max_length=500, pattern=r"^[^\x00]*$"
    )
    feature_flags: dict[Literal["study_center", "intelligence_hub", "workspaces"], bool] | None = None
    max_upload_mb_override: int | None = Field(default=None, ge=1, le=100)


# ---------------------------------------------------------------------------
# 9.1 Advanced Workspaces
# ---------------------------------------------------------------------------


@router.patch("/workspaces/{wid}/settings")
async def update_workspace_settings(
    wid: UUID, body: WorkspaceSettingsPatch, u: CurrentUser
) -> dict:
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        if access["role"] not in ("owner", "admin"):
            raise HTTPException(403, "Workspace owner or admin access required.")
        updates: dict[str, Any] = {}
        payload = body.model_dump(exclude_unset=True)
        for field in ("department", "brand_name", "brand_color"):
            if field in payload:
                val = payload[field]
                updates[field] = val.strip() if isinstance(val, str) else val
        if not updates:
            return {"ok": True, "workspace_id": str(wid)}
        set_clause = ", ".join(f"{k} = :{k}" for k in updates)
        updates["wid"] = wid
        row = await s.one(
            f"UPDATE public.workspaces SET {set_clause} WHERE id = :wid "
            "RETURNING id, department, brand_name, brand_color",
            **updates,
        )
        if not row:
            raise HTTPException(404, "Workspace unavailable.")
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "workspace.settings.updated",
            {"fields": sorted(payload.keys())},
        )
    return {"ok": True, "settings": row}


@router.patch("/workspaces/{wid}/members/{member_id}/role")
async def update_member_role(
    wid: UUID, member_id: UUID, body: MemberRolePatch, u: CurrentUser
) -> dict:
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        if not access["is_owner"]:
            raise HTTPException(
                403, "Only the workspace owner can change member roles."
            )
        row = await s.one(
            """UPDATE public.workspace_members
               SET role = :role
               WHERE workspace_id = :wid AND user_id = :mid
               RETURNING workspace_id, user_id, role""",
            wid=wid,
            mid=member_id,
            role=body.role,
        )
        if not row:
            raise HTTPException(404, "Workspace member not found.")
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "member.role.updated",
            {"member_id": str(member_id), "role": body.role},
        )
    return {"ok": True, "member": row}


@router.patch("/workspaces/{wid}/documents/{did}/approval")
async def update_document_approval(
    wid: UUID, did: UUID, body: DocumentApprovalPatch, u: CurrentUser
) -> dict:
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        if access["role"] not in ("owner", "admin"):
            raise HTTPException(403, "Workspace owner or admin access required.")
        row = await s.one(
            """UPDATE public.workspace_docs
               SET approval_status = :status
               WHERE workspace_id = :wid AND document_id = :did
               RETURNING workspace_id, document_id, approval_status""",
            wid=wid,
            did=did,
            status=body.status,
        )
        if not row:
            raise HTTPException(404, "Shared document not found.")
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "document.approval.updated",
            {"document_id": str(did), "approval_status": body.status},
        )
    return {"ok": True, "document": row}


@router.post("/workspaces/{wid}/transfer")
async def transfer_workspace_ownership(
    wid: UUID, body: WorkspaceTransferBody, u: CurrentUser
) -> dict:
    if body.confirm != "TRANSFER":
        raise HTTPException(422, 'confirm must equal "TRANSFER".')
    if body.new_owner_id == u["id"]:
        raise HTTPException(422, "Cannot transfer ownership to yourself.")
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        if not access["is_owner"]:
            raise HTTPException(403, "Only the workspace owner can transfer ownership.")
        member = await s.one(
            """SELECT user_id FROM public.workspace_members
               WHERE workspace_id = :wid AND user_id = :new_owner AND accepted = true""",
            wid=wid,
            new_owner=body.new_owner_id,
        )
        if not member:
            raise HTTPException(
                404, "New owner must be an accepted member of this workspace."
            )
        result = await s.one(
            "SELECT public.dm_handover(:w,:target) AS ok",
            w=wid, target=body.new_owner_id,
        )
        if not result["ok"]:
            raise HTTPException(
                409, "Stop sharing all documents first and choose an active member below the ownership limit."
            )
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "workspace.ownership.transferred",
            {"from_owner_id": str(u["id"]), "to_owner_id": str(body.new_owner_id)},
        )
    return {
        "ok": True,
        "workspace_id": str(wid),
        "new_owner_id": str(body.new_owner_id),
    }


@router.get("/workspaces/{wid}/comments")
async def list_workspace_comments(
    wid: UUID,
    u: CurrentUser,
    document_id: UUID | None = None,
) -> dict:
    async with db(u["id"]) as s:
        await _workspace_access(s, wid, u["id"])
        if document_id is not None:
            rows = await s.rows(
                """SELECT c.id, c.workspace_id, c.document_id, c.user_id,
                          a.name AS author_name, a.email AS author_email,
                          c.body, c.kind, c.page_number, c.parent_id, c.mentions, c.created_at
                   FROM public.workspace_comments c
                   JOIN public.users a ON a.id = c.user_id
                   WHERE c.workspace_id = :wid AND c.document_id = :did
                   ORDER BY c.created_at DESC, c.id DESC
                   LIMIT 200""",
                wid=wid,
                did=document_id,
            )
        else:
            rows = await s.rows(
                """SELECT c.id, c.workspace_id, c.document_id, c.user_id,
                          a.name AS author_name, a.email AS author_email,
                          c.body, c.kind, c.page_number, c.parent_id, c.mentions, c.created_at
                   FROM public.workspace_comments c
                   JOIN public.users a ON a.id = c.user_id
                   WHERE c.workspace_id = :wid
                   ORDER BY c.created_at DESC, c.id DESC
                   LIMIT 200""",
                wid=wid,
            )
    return {"items": rows}


@router.post("/workspaces/{wid}/comments", status_code=201)
async def create_workspace_comment(
    wid: UUID, body: CommentCreateBody, u: CurrentUser
) -> dict:
    cleaned_body = body.body.strip()
    if not cleaned_body:
        raise HTTPException(422, "Comment body cannot be blank.")
    from sqlalchemy.exc import IntegrityError

    emails = re.findall(r"(?<!\S)@([\w.+-]+@[\w.-]+\.[a-zA-Z]{2,})", cleaned_body)
    cleaned_mentions = sorted({m.strip().lower() for m in emails + body.mentions})
    if len(cleaned_mentions) > 25 or any(not m or len(m) > 254 or "\x00" in m for m in cleaned_mentions):
        raise HTTPException(422, "Mention up to 25 teammates by email.")
    if (body.kind == "annotation") != (body.page_number is not None) or (
        body.kind == "annotation" and body.document_id is None
    ):
        raise HTTPException(422, "Annotations need a shared document and page.")
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        if access["role"] == "viewer" and body.kind != "comment":
            raise HTTPException(403, "Only editors and managers can add notes and annotations.")
        if body.document_id and not await s.one(
            """SELECT id FROM dm_shared(:w,NULL,NULL)
               WHERE id=:d AND page_count>=:page""",
            w=wid, d=body.document_id, page=body.page_number or 1,
        ):
            raise HTTPException(404, "Shared page unavailable.")
        if body.parent_id and not await s.one(
            """SELECT id FROM workspace_comments WHERE workspace_id=:w AND id=:parent
               AND parent_id IS NULL AND document_id IS NOT DISTINCT FROM :d""",
            w=wid, parent=body.parent_id, d=body.document_id,
        ):
            raise HTTPException(404, "Conversation unavailable.")
        try:
            row = await s.one(
                """INSERT INTO public.workspace_comments
                   (workspace_id,document_id,user_id,body,mentions,kind,page_number,parent_id)
                   VALUES (:wid,:did,:uid,:body,:mentions,:kind,:page,:parent)
                   RETURNING id,workspace_id,document_id,user_id,body,mentions,kind,
                             page_number,parent_id,created_at""",
                wid=wid, did=body.document_id, uid=u["id"], body=cleaned_body,
                mentions=cleaned_mentions, kind=body.kind, page=body.page_number,
                parent=body.parent_id,
            )
        except IntegrityError as exc:
            raise HTTPException(422, "Check the document and mention only other teammates with access.") from exc
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "comment.created",
            {
                "comment_id": str(row["id"]),
                "document_id": str(body.document_id) if body.document_id else None,
            },
        )
    return {"ok": True, "comment": row}


@router.delete("/workspaces/{wid}/comments/{cid}")
async def delete_workspace_comment(wid: UUID, cid: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        comment = await s.one(
            "SELECT id, user_id FROM public.workspace_comments WHERE id = :cid AND workspace_id = :wid",
            cid=cid,
            wid=wid,
        )
        if not comment:
            raise HTTPException(404, "Comment not found.")
        if comment["user_id"] != u["id"] and not access["is_owner"]:
            raise HTTPException(
                403, "Only the comment author or workspace owner can delete."
            )
        await s.execute(
            text(
                "DELETE FROM public.workspace_comments WHERE id = :cid AND workspace_id = :wid"
            ),
            {"cid": cid, "wid": wid},
        )
        await _log_ws_activity(
            s, wid, u["id"], "comment.deleted", {"comment_id": str(cid)}
        )
    return {"ok": True, "id": str(cid)}


@router.get("/workspaces/{wid}/activity")
async def list_workspace_activity(
    wid: UUID,
    u: CurrentUser,
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
) -> dict:
    async with db(u["id"]) as s:
        await _workspace_access(s, wid, u["id"])
        rows = await s.rows(
            """SELECT a.id, a.workspace_id, a.actor_id,
                      u.name AS actor_name, u.email AS actor_email,
                      a.action, a.details, a.created_at
               FROM public.workspace_activity a
               LEFT JOIN public.users u ON u.id = a.actor_id
               WHERE a.workspace_id = :wid
               ORDER BY a.created_at DESC, a.id DESC
               LIMIT 51 OFFSET :offset""",
            wid=wid,
            offset=offset,
        )
    return {"items": rows[:50], "more": len(rows) > 50}


# ---------------------------------------------------------------------------
# 9.2 - 9.4 Advanced Admin & Platform Management (platform admin ONLY)
# ---------------------------------------------------------------------------


@router.get("/admin/analytics")
async def admin_analytics(u: CurrentUser) -> dict:
    _require_platform_admin(u)
    async with db(u["id"]) as s:
        row = await s.one("SELECT public.dm_management_report() AS report")
    if not row.get("report"):
        raise HTTPException(403, "Administrator access required.")
    return row["report"]


async def _account_target(s, uid: UUID, actor_id: UUID) -> dict:
    row = await s.one(
        "SELECT role, email FROM public.users WHERE id=:uid FOR UPDATE", uid=uid
    )
    if not row:
        raise HTTPException(404, "User not found.")
    if uid == actor_id or row["role"] == "admin":
        raise HTTPException(403, "Administrator accounts are protected.")
    return row


@router.post("/admin/users/{uid}/revoke-sessions")
async def admin_revoke_sessions(uid: UUID, request: Request, u: CurrentUser) -> dict:
    _require_platform_admin(u, "admin")
    async with db(u["id"]) as s:
        await _account_target(s, uid, u["id"])
        await s.rows("DELETE FROM public.sessions WHERE user_id=:uid", uid=uid)
        await _log_platform_audit(
            s, request, u["id"], "user.revoke_sessions", {"target_user_id": str(uid)}
        )
    return {"ok": True}


@router.post("/admin/users/{uid}/password-reset")
async def admin_password_reset(uid: UUID, request: Request, u: CurrentUser) -> dict:
    _require_platform_admin(u, "admin")
    async with db(u["id"]) as s:
        row = await _account_target(s, uid, u["id"])
        await _log_platform_audit(
            s,
            request,
            u["id"],
            "user.password_reset_requested",
            {"target_user_id": str(uid)},
        )
    return await auth.forgot_password(Address(email=row["email"]))


@router.patch("/admin/users/{uid}/status")
async def admin_set_user_status(
    uid: UUID, body: UserStatusPatch, request: Request, u: CurrentUser
) -> dict:
    _require_platform_admin(u, "admin")
    if uid == u["id"] and body.suspended:
        raise HTTPException(400, "Administrators cannot suspend their own account.")
    reason = (body.reason or "").strip() or None
    async with db(u["id"]) as s:
        await _account_target(s, uid, u["id"])
        row = await s.one(
            """UPDATE public.users
               SET suspended = :suspended
               WHERE id = :uid
               RETURNING id, email, suspended""",
            uid=uid,
            suspended=body.suspended,
        )
        if not row:
            raise HTTPException(404, "User not found.")
        # Also clear sessions created by earlier releases while suspended.
        await s.rows("DELETE FROM public.sessions WHERE user_id=:uid", uid=uid)
        await _log_platform_audit(
            s,
            request,
            u["id"],
            "user.suspend" if body.suspended else "user.unsuspend",
            {
                "target_user_id": str(uid),
                "target_email": row["email"],
                "suspended": body.suspended,
                "reason": reason,
            },
        )
    return {"ok": True, "user": row}


@router.patch("/admin/users/{uid}/pro-temp")
async def admin_grant_temp_pro(
    uid: UUID, body: TempProPatch, request: Request, u: CurrentUser
) -> dict:
    _require_platform_admin(u, "admin")
    days = _clamp_days(body.days)
    reason = (body.reason or "").strip() or None
    async with db(u["id"]) as s:
        target = await _account_target(s, uid, u["id"])
        grant = await s.one(
            "SELECT public.dm_temp_pro(:uid, :days) AS expiry",
            uid=uid,
            days=days,
        )
        expires_at = grant["expiry"]
        if not expires_at:
            raise HTTPException(409, "Subscription or checkout already in progress.")
        row = {"id": uid, "email": target["email"], "pro_expires_at": expires_at}
        await _log_platform_audit(
            s,
            request,
            u["id"],
            "pro.temp_grant",
            {
                "target_user_id": str(uid),
                "target_email": row["email"],
                "days": days,
                "pro_expires_at": expires_at.isoformat(),
                "reason": reason,
            },
        )
    return {"ok": True, "user": row}


@router.get("/tickets")
async def list_my_tickets(u: CurrentUser, offset: int = Query(0, ge=0, le=2147483647)) -> dict:
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, subject, message, category, status, priority, admin_note, created_at, updated_at
               FROM public.support_tickets WHERE user_id=:uid
               ORDER BY updated_at DESC, id DESC LIMIT 51 OFFSET :offset""",
            uid=u["id"], offset=offset,
        )
    return {"items": rows[:50], "more": len(rows) > 50}


@router.post("/tickets", status_code=201)
async def create_ticket(body: TicketCreateBody, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        row = await s.one(
            """INSERT INTO public.support_tickets (user_id, subject, message, category)
               VALUES (:uid, :subject, :message, :category)
               RETURNING id, subject, message, category, status, priority, created_at, updated_at""",
            uid=u["id"], **body.model_dump(),
        )
    return {"ok": True, "ticket": row}


@router.get("/tickets/{tid}/replies")
async def ticket_thread(tid: UUID, u: CurrentUser, before: int = Query(9223372036854775807, gt=0, le=9223372036854775807)) -> dict:
    async with db(u["id"]) as s:
        if not await s.one(
            """SELECT id FROM public.support_tickets WHERE id=:tid AND (user_id=:uid OR :admin)""",
            tid=tid, uid=u["id"], admin=effective_admin_role(u) in ("support", "admin", "owner"),
        ):
            raise HTTPException(404, "Ticket not found.")
        rows = await s.rows(
            """SELECT id,from_admin,message,created_at FROM public.ticket_replies
               WHERE ticket_id=:tid AND id<:before ORDER BY id DESC LIMIT 51""",
            tid=tid, before=before,
        )
    return {"items": rows[:50][::-1], "more": len(rows) > 50}


@router.post("/tickets/{tid}/replies", status_code=201)
async def reply_ticket(tid: UUID, body: TicketReply, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE public.support_tickets SET status='open',updated_at=now()
               WHERE id=:tid AND user_id=:uid AND status<>'closed' RETURNING id""",
            tid=tid, uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Ticket unavailable or closed.")
        await s.rows(
            """INSERT INTO public.ticket_replies(ticket_id,from_admin,message)
               VALUES (:tid,false,:message)""", tid=tid, message=body.message,
        )
    return {"ok": True}


@router.post("/tickets/{tid}/close")
async def close_ticket(tid: UUID, u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE public.support_tickets SET status='closed',updated_at=now()
               WHERE id=:tid AND user_id=:uid AND status<>'closed' RETURNING id""",
            tid=tid, uid=u["id"],
        )
        if not row:
            raise HTTPException(404, "Ticket unavailable or closed.")
    return {"ok": True}


@router.get("/admin/tickets")
async def admin_list_tickets(
    u: CurrentUser,
    status: TicketStatus | Literal["all"] = "all",
    priority: Priority | Literal["all"] = "all",
    q: str = Query("", max_length=200, pattern=r"^[^\x00]*$"),
    offset: int = Query(0, ge=0, le=2147483647),
) -> dict:
    _require_platform_admin(u, "support")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT t.*, a.email AS user_email FROM public.support_tickets t
               JOIN public.dm_business_accounts() a ON a.id=t.user_id
               WHERE (:status='all' OR t.status=:status)
                 AND (:priority='all' OR t.priority=:priority)
                 AND strpos(lower(concat_ws(' ',t.id,t.subject,t.message,t.category,a.email)),lower(:q))>0
               ORDER BY t.updated_at DESC,t.id DESC LIMIT 51 OFFSET :offset""",
            status=status, priority=priority, q=q.strip(), offset=offset,
        )
    return {"items": rows[:50], "more": len(rows) > 50}


@router.patch("/admin/tickets/{tid}")
async def admin_update_ticket(
    tid: UUID, body: TicketAdminPatch, request: Request, u: CurrentUser
) -> dict:
    _require_platform_admin(u, "support")
    async with db(u["id"]) as s:
        previous = await s.one(
            "SELECT status,priority,admin_note,created_at,updated_at FROM public.support_tickets WHERE id=:tid FOR UPDATE",
            tid=tid,
        )
        if not previous:
            raise HTTPException(404, "Ticket not found.")
        row = await s.one(
            """UPDATE public.support_tickets SET status=:status, priority=coalesce(:priority,priority),
               admin_note=coalesce(:admin_note,admin_note),updated_at=now()
               WHERE id=:tid RETURNING id,user_id,status,priority,admin_note,updated_at""",
            tid=tid, **body.model_dump(),
        )
        if body.admin_note:
            await s.rows(
                """INSERT INTO public.ticket_replies(ticket_id,from_admin,message)
                   VALUES (:tid,true,:message)""", tid=tid, message=body.admin_note,
            )
        if body.admin_note or previous["status"] != row["status"]:
            await s.rows(
                """INSERT INTO public.notifications(user_id,kind,title,body)
                   VALUES (:uid,'system','Support ticket updated','Open Help & Support to view your ticket.')""",
                uid=row["user_id"],
            )
        await _log_platform_audit(
            s, request, u["id"], "ticket.updated",
            {"ticket_id": str(tid), "target_id": str(row["user_id"]), "status": body.status,
             "priority": row["priority"], "replied": bool(body.admin_note)},
        )
    return {"ok": True, "ticket": row}


@router.get("/admin/announcements")
async def announcements(u: CurrentUser, offset: int = Query(0, ge=0, le=2147483647)) -> dict:
    _require_platform_admin(u)
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT *, CASE WHEN archived THEN 'Archived' WHEN publish_at IS NULL THEN 'Draft'
               WHEN publish_at>now() THEN 'Scheduled' WHEN expires_at<=now() THEN 'Expired'
               ELSE 'Published' END AS status FROM public.announcements
               ORDER BY updated_at DESC,id DESC LIMIT 21 OFFSET :offset""", offset=offset,
        )
    return {"items": rows[:20], "more": len(rows)>20}


async def _save_announcement(body: AnnouncementBody, request: Request, u: dict, aid: UUID | None = None):
    _require_platform_admin(u, "admin")
    now = datetime.now(UTC)
    if body.action == "schedule":
        if not body.publish_at or body.publish_at <= now:
            raise HTTPException(422, "Choose a future publication time.")
    elif body.publish_at is not None:
        raise HTTPException(422, "Publication time is only for scheduled announcements.")
    if body.expires_at and body.expires_at <= (body.publish_at or now):
        raise HTTPException(422, "Expiry must follow publication and be in the future.")
    params = body.model_dump(exclude={"action"})
    if body.action == "publish":
        params["publish_at"] = now
    async with db(u["id"]) as s:
        if aid:
            row = await s.one(
                """UPDATE public.announcements SET title=:title,body=:body,audience=:audience,
                   kind=:kind,publish_at=:publish_at,expires_at=:expires_at,updated_at=now()
                   WHERE id=:aid AND NOT archived RETURNING *""", aid=aid, **params,
            )
            if not row:
                raise HTTPException(404, "Announcement unavailable or archived.")
        else:
            row = await s.one(
                """INSERT INTO public.announcements(title,body,audience,kind,publish_at,expires_at)
                   VALUES (:title,:body,:audience,:kind,:publish_at,:expires_at) RETURNING *""", **params,
            )
        event = {"draft": "edited" if aid else "created", "schedule":"scheduled", "publish":"published"}[body.action]
        await _log_platform_audit(s, request, u["id"], "announcement."+event,
            {"announcement_id":str(row["id"]), "audience":body.audience,
             "publish_at":row["publish_at"].isoformat() if row["publish_at"] else None})
    return row


@router.post("/admin/announcements", status_code=201)
async def create_announcement(body: AnnouncementBody, request: Request, u: CurrentUser):
    return await _save_announcement(body, request, u)


@router.patch("/admin/announcements/{aid}")
async def edit_announcement(aid: UUID, body: AnnouncementBody, request: Request, u: CurrentUser):
    return await _save_announcement(body, request, u, aid)


@router.post("/admin/announcements/{aid}/archive")
async def archive_announcement(aid: UUID, request: Request, u: CurrentUser):
    _require_platform_admin(u, "admin")
    async with db(u["id"]) as s:
        if not await s.one(
            """UPDATE public.announcements SET archived=true,updated_at=now()
               WHERE id=:aid AND NOT archived RETURNING id""", aid=aid,
        ):
            raise HTTPException(404, "Announcement unavailable or archived.")
        await _log_platform_audit(s, request, u["id"], "announcement.archived",
                                  {"announcement_id":str(aid)})
    return {"ok": True}



@router.get("/platform/banner")
async def platform_banner(u: CurrentUser) -> dict:
    """Read-only announcement and maintenance flag for signed-in users."""
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT key, value FROM public.platform_settings
               WHERE key IN ('maintenance_mode', 'announcement')"""
        )
    data = {r["key"]: r["value"] for r in rows}
    maint_raw = data.get("maintenance_mode")
    ann_raw = data.get("announcement")
    maintenance = (
        bool(maint_raw.get("enabled", False))
        if isinstance(maint_raw, dict)
        else bool(maint_raw)
    )
    announcement = (
        str(ann_raw.get("text", ""))
        if isinstance(ann_raw, dict)
        else (str(ann_raw) if ann_raw else "")
    )
    return {
        "maintenance_mode": maintenance,
        "announcement": announcement,
    }


@router.get("/admin/platform/settings")
async def admin_get_platform_settings(u: CurrentUser) -> dict:
    _require_platform_admin(u)
    async with db(u["id"]) as s:
        rows = await s.rows(
            "SELECT key, value, updated_by, updated_at FROM public.platform_settings ORDER BY key"
        )
    raw = {r["key"]: r["value"] for r in rows}
    return {
        "maintenance_mode": bool(raw.get("maintenance_mode", {}).get("enabled", False))
        if isinstance(raw.get("maintenance_mode"), dict)
        else False,
        "announcement": str(raw.get("announcement", {}).get("text", ""))
        if isinstance(raw.get("announcement"), dict)
        else "",
        "feature_flags": raw.get("feature_flags", {})
        if isinstance(raw.get("feature_flags"), dict)
        else {},
        "max_upload_mb_override": raw.get("max_upload_mb_override", {}).get("value")
        if isinstance(raw.get("max_upload_mb_override"), dict)
        else None,
    }


@router.patch("/admin/platform/settings")
async def admin_patch_platform_settings(
    body: PlatformSettingsPatch, request: Request, u: CurrentUser
) -> dict:
    _require_platform_admin(u, "admin")
    payload = body.model_dump(exclude_unset=True)
    if not payload:
        return {"ok": True, "updated": []}
    if (
        "max_upload_mb_override" in payload
        and payload["max_upload_mb_override"] is not None
    ):
        mb = payload["max_upload_mb_override"]
        if not (1 <= mb <= 100):
            raise HTTPException(
                422, "max_upload_mb_override must be between 1 and 100."
            )
    storage_values: dict[str, Any] = {}
    if "maintenance_mode" in payload and payload["maintenance_mode"] is not None:
        storage_values["maintenance_mode"] = {
            "enabled": bool(payload["maintenance_mode"])
        }
    if "announcement" in payload:
        storage_values["announcement"] = {
            "text": (payload["announcement"] or "").strip()
        }
    if "feature_flags" in payload and payload["feature_flags"] is not None:
        storage_values["feature_flags"] = {
            str(k)[:80]: bool(v) for k, v in payload["feature_flags"].items()
        }
    if "max_upload_mb_override" in payload:
        storage_values["max_upload_mb_override"] = {
            "value": payload["max_upload_mb_override"]
        }

    if not storage_values:
        raise HTTPException(422, "No settings supplied.")
    async with db(u["id"]) as s:
        for key, value in storage_values.items():
            await s.execute(
                text(
                    """INSERT INTO public.platform_settings (key, value, updated_by, updated_at)
                       VALUES (:k, CAST(:v AS jsonb), :uid, now())
                       ON CONFLICT (key) DO UPDATE
                       SET value = CASE WHEN EXCLUDED.key='feature_flags'
                           THEN platform_settings.value || EXCLUDED.value ELSE EXCLUDED.value END,
                           updated_by = :uid, updated_at = now()"""
                ),
                {"k": key, "v": json.dumps(value), "uid": u["id"]},
            )
        await _log_platform_audit(
            s,
            request,
            u["id"],
            "platform.settings.updated",
            {"keys": sorted(storage_values.keys()), "values": storage_values},
        )
    return {"ok": True, "updated": sorted(storage_values.keys())}


@router.get("/admin/subscription-matrix")
async def admin_subscription_matrix(u: CurrentUser) -> dict:
    _require_platform_admin(u)
    return SUBSCRIPTION_MATRIX_PROPOSAL
