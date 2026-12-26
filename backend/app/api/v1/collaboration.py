"""Phase 9: Advanced Workspace Collaboration, Support Tickets & Platform Administration.

Security invariant:
    Workspace ``admin`` role grants collaboration management ONLY inside that workspace.
    All ``/admin/*`` and platform-wide write endpoints strictly require ``u["role"] == "admin"``.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from ...core.database import db
from ...core.security import CurrentUser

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
            "price_usd_monthly": 0,
            "proposed_limits": {
                "documents": 5,
                "pages_per_pdf": 50,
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
            "price_usd_monthly": 12,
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
            "price_usd_monthly": 39,
            "proposed_limits": {
                "documents": 1000,
                "pages_per_pdf": 500,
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


def _require_platform_admin(u: dict) -> None:
    """Strictly enforce platform-level administrator role (never workspace role)."""
    if u.get("role") != "admin":
        raise HTTPException(403, "Administrator access required.")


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

    new_owner_id: UUID
    confirm: Literal["TRANSFER"]


class CommentCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")
    document_id: UUID | None = None
    mentions: list[str] = Field(default_factory=list, max_length=25)


class UserStatusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    suspended: bool
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class TempProPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    days: int = Field(ge=1, le=365)
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class TicketCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    subject: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]*$")
    message: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")
    category: str = Field(default="general", min_length=1, max_length=60, pattern=r"^[^\x00]*$")


class TicketAdminPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["open", "in_progress", "resolved"]
    admin_note: str | None = Field(default=None, max_length=1000, pattern=r"^[^\x00]*$")


class PlatformSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    maintenance_mode: bool | None = None
    announcement: str | None = Field(default=None, max_length=500, pattern=r"^[^\x00]*$")
    feature_flags: dict[str, bool] | None = None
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
            s, wid, u["id"], "workspace.settings.updated", {"fields": sorted(payload.keys())}
        )
    return {"ok": True, "settings": row}


@router.patch("/workspaces/{wid}/members/{member_id}/role")
async def update_member_role(
    wid: UUID, member_id: UUID, body: MemberRolePatch, u: CurrentUser
) -> dict:
    async with db(u["id"]) as s:
        access = await _workspace_access(s, wid, u["id"])
        if not access["is_owner"]:
            raise HTTPException(403, "Only the workspace owner can change member roles.")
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
        await s.execute(
            text(
                "UPDATE public.workspaces SET owner_id = :new_owner WHERE id = :wid AND owner_id = :old_owner"
            ),
            {"new_owner": body.new_owner_id, "wid": wid, "old_owner": u["id"]},
        )
        await s.execute(
            text(
                "UPDATE public.workspace_members SET owner_id = :new_owner WHERE workspace_id = :wid"
            ),
            {"new_owner": body.new_owner_id, "wid": wid},
        )
        await s.execute(
            text(
                "UPDATE public.workspace_docs SET owner_id = :new_owner WHERE workspace_id = :wid"
            ),
            {"new_owner": body.new_owner_id, "wid": wid},
        )
        await s.execute(
            text(
                """DELETE FROM public.workspace_members
                   WHERE workspace_id = :wid AND user_id = :new_owner"""
            ),
            {"wid": wid, "new_owner": body.new_owner_id},
        )
        await s.execute(
            text(
                """INSERT INTO public.workspace_members (workspace_id, owner_id, user_id, accepted, role)
                   VALUES (:wid, :new_owner, :old_owner, true, 'admin')
                   ON CONFLICT (workspace_id, user_id)
                   DO UPDATE SET owner_id = :new_owner, accepted = true, role = 'admin'"""
            ),
            {"wid": wid, "new_owner": body.new_owner_id, "old_owner": u["id"]},
        )
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "workspace.ownership.transferred",
            {"from_owner_id": str(u["id"]), "to_owner_id": str(body.new_owner_id)},
        )
    return {"ok": True, "workspace_id": str(wid), "new_owner_id": str(body.new_owner_id)}


@router.get("/workspaces/{wid}/comments")
async def list_workspace_comments(
    wid: UUID,
    u: CurrentUser,
    document_id: UUID | None = Query(default=None),
) -> dict:
    async with db(u["id"]) as s:
        await _workspace_access(s, wid, u["id"])
        if document_id is not None:
            rows = await s.rows(
                """SELECT c.id, c.workspace_id, c.document_id, c.user_id,
                          a.name AS author_name, a.email AS author_email,
                          c.body, c.mentions, c.created_at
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
                          c.body, c.mentions, c.created_at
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
    cleaned_mentions = [m.strip()[:100] for m in body.mentions if m and m.strip()]
    async with db(u["id"]) as s:
        await _workspace_access(s, wid, u["id"])
        row = await s.one(
            """INSERT INTO public.workspace_comments
               (workspace_id, document_id, user_id, body, mentions)
               VALUES (:wid, :did, :uid, :body, :mentions)
               RETURNING id, workspace_id, document_id, user_id, body, mentions, created_at""",
            wid=wid,
            did=body.document_id,
            uid=u["id"],
            body=cleaned_body,
            mentions=cleaned_mentions,
        )
        await _log_ws_activity(
            s,
            wid,
            u["id"],
            "comment.created",
            {"comment_id": str(row["id"]), "document_id": str(body.document_id) if body.document_id else None},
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
            raise HTTPException(403, "Only the comment author or workspace owner can delete.")
        await s.execute(
            text("DELETE FROM public.workspace_comments WHERE id = :cid AND workspace_id = :wid"),
            {"cid": cid, "wid": wid},
        )
        await _log_ws_activity(s, wid, u["id"], "comment.deleted", {"comment_id": str(cid)})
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
        activity = await s.one(
            """SELECT
                 count(*) FILTER (
                   WHERE coalesce(last_active_at, created_at) >= now() - interval '1 day'
                 )::int AS dau,
                 count(*) FILTER (
                   WHERE coalesce(last_active_at, created_at) >= now() - interval '30 days'
                 )::int AS mau,
                 count(*)::int AS total_users,
                 count(*) FILTER (WHERE created_at >= now() - interval '7 days')::int AS signups_7d,
                 count(*) FILTER (WHERE created_at >= now() - interval '30 days')::int AS signups_30d,
                 count(*) FILTER (WHERE suspended)::int AS suspended_users
               FROM public.users"""
        )
        conversions = await s.one(
            """SELECT
                 count(*) FILTER (
                   WHERE status = 'active' AND coalesce(provider, '') = 'simulated'
                 )::int AS simulated,
                 count(*) FILTER (
                   WHERE status = 'active' AND coalesce(provider, '') IN ('complimentary', 'admin', 'manual')
                 )::int AS complimentary,
                 count(*) FILTER (
                   WHERE status = 'active' AND coalesce(provider, '') NOT IN ('', 'simulated', 'complimentary', 'admin', 'manual')
                 )::int AS paid
               FROM public.subscriptions"""
        )
        indexing = await s.one(
            """SELECT
                 count(*) FILTER (WHERE status = 'ready')::int AS ready_count,
                 count(*) FILTER (WHERE status = 'failed')::int AS failed_count,
                 count(*) FILTER (WHERE status IN ('queued', 'processing'))::int AS in_progress_count,
                 coalesce(sum(size_bytes), 0)::bigint AS storage_bytes
               FROM public.documents"""
        )
        latency = await s.one(
            """SELECT
                 coalesce(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), 0)::float AS p50_ms,
                 coalesce(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), 0)::float AS p95_ms
               FROM public.usage_records
               WHERE created_at >= now() - interval '30 days' AND latency_ms IS NOT NULL"""
        )
        spend = await s.one(
            """SELECT
                 coalesce(sum(cost_micros), 0)::bigint AS total_micros,
                 coalesce(sum(cost_micros) FILTER (WHERE created_at >= now() - interval '30 days'), 0)::bigint AS monthly_micros
               FROM public.ai_charges"""
        )
        features = await s.one(
            """SELECT
                 (SELECT count(*)::int FROM public.workspaces) AS workspaces,
                 (SELECT count(*)::int FROM public.workspace_comments) AS workspace_comments,
                 (SELECT count(*)::int FROM public.support_tickets) AS support_tickets,
                 (SELECT count(*)::int FROM public.conversations) AS conversations,
                 (SELECT count(*)::int FROM public.messages) AS messages"""
        )
    return {
        "active_users": {
            "dau": activity["dau"] if activity else 0,
            "mau": activity["mau"] if activity else 0,
        },
        "registrations": {
            "total": activity["total_users"] if activity else 0,
            "last_7d": activity["signups_7d"] if activity else 0,
            "last_30d": activity["signups_30d"] if activity else 0,
            "suspended": activity["suspended_users"] if activity else 0,
        },
        "conversions": {
            "simulated": conversions["simulated"] if conversions else 0,
            "complimentary": conversions["complimentary"] if conversions else 0,
            "paid": conversions["paid"] if conversions else 0,
        },
        "indexing": {
            "success": indexing["ready_count"] if indexing else 0,
            "failed": indexing["failed_count"] if indexing else 0,
            "in_progress": indexing["in_progress_count"] if indexing else 0,
        },
        "latency_ms": {
            "p50": round(latency["p50_ms"], 2) if latency else 0.0,
            "p95": round(latency["p95_ms"], 2) if latency else 0.0,
        },
        "ai_spend": {
            "total_usd": float(spend["total_micros"]) / 1_000_000 if spend else 0.0,
            "monthly_usd": float(spend["monthly_micros"]) / 1_000_000 if spend else 0.0,
        },
        "storage_bytes": int(indexing["storage_bytes"]) if indexing else 0,
        "features": features or {},
    }


@router.patch("/admin/users/{uid}/status")
async def admin_set_user_status(
    uid: UUID, body: UserStatusPatch, request: Request, u: CurrentUser
) -> dict:
    _require_platform_admin(u)
    if uid == u["id"] and body.suspended:
        raise HTTPException(400, "Administrators cannot suspend their own account.")
    reason = (body.reason or "").strip() or None
    async with db(u["id"]) as s:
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
    _require_platform_admin(u)
    days = _clamp_days(body.days)
    expires_at = datetime.now(UTC) + timedelta(days=days)
    reason = (body.reason or "").strip() or None
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE public.users
               SET pro_expires_at = :expires_at
               WHERE id = :uid
               RETURNING id, email, pro_expires_at""",
            uid=uid,
            expires_at=expires_at,
        )
        if not row:
            raise HTTPException(404, "User not found.")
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
async def list_my_tickets(u: CurrentUser) -> dict:
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, subject, message, category, status, admin_note, created_at, updated_at
               FROM public.support_tickets
               WHERE user_id = :uid
               ORDER BY created_at DESC, id DESC
               LIMIT 100""",
            uid=u["id"],
        )
    return {"items": rows}


@router.post("/tickets", status_code=201)
async def create_ticket(body: TicketCreateBody, u: CurrentUser) -> dict:
    subject = body.subject.strip()
    message = body.message.strip()
    category = body.category.strip() or "general"
    if not subject or not message:
        raise HTTPException(422, "Subject and message are required.")
    async with db(u["id"]) as s:
        row = await s.one(
            """INSERT INTO public.support_tickets (user_id, subject, message, category)
               VALUES (:uid, :subject, :message, :category)
               RETURNING id, subject, message, category, status, created_at, updated_at""",
            uid=u["id"],
            subject=subject,
            message=message,
            category=category,
        )
    return {"ok": True, "ticket": row}


@router.get("/admin/tickets")
async def admin_list_tickets(
    u: CurrentUser,
    status: Literal["open", "in_progress", "resolved", "all"] = Query(default="all"),
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
) -> dict:
    _require_platform_admin(u)
    where = "" if status == "all" else "WHERE t.status = :status"
    params: dict[str, Any] = {"offset": offset}
    if status != "all":
        params["status"] = status
    async with db(u["id"]) as s:
        rows = await s.rows(
            f"""SELECT t.id, t.user_id, a.email AS user_email, t.subject, t.message,
                       t.category, t.status, t.admin_note, t.created_at, t.updated_at
                FROM public.support_tickets t
                JOIN public.users a ON a.id = t.user_id
                {where}
                ORDER BY t.created_at DESC, t.id DESC
                LIMIT 51 OFFSET :offset""",
            **params,
        )
    return {"items": rows[:50], "more": len(rows) > 50}


@router.patch("/admin/tickets/{tid}")
async def admin_update_ticket(
    tid: UUID, body: TicketAdminPatch, request: Request, u: CurrentUser
) -> dict:
    _require_platform_admin(u)
    note = (body.admin_note or "").strip() or None
    async with db(u["id"]) as s:
        row = await s.one(
            """UPDATE public.support_tickets
               SET status = :status,
                   admin_note = coalesce(:admin_note, admin_note),
                   updated_at = now()
               WHERE id = :tid
               RETURNING id, user_id, status, admin_note, updated_at""",
            tid=tid,
            status=body.status,
            admin_note=note,
        )
        if not row:
            raise HTTPException(404, "Ticket not found.")
        await _log_platform_audit(
            s,
            request,
            u["id"],
            "ticket.updated",
            {"ticket_id": str(tid), "status": body.status},
        )
    return {"ok": True, "ticket": row}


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
    maintenance = bool(maint_raw.get("enabled", False)) if isinstance(maint_raw, dict) else bool(maint_raw)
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
    _require_platform_admin(u)
    payload = body.model_dump(exclude_unset=True)
    if not payload:
        return {"ok": True, "updated": []}
    if "max_upload_mb_override" in payload and payload["max_upload_mb_override"] is not None:
        mb = payload["max_upload_mb_override"]
        if not (1 <= mb <= 100):
            raise HTTPException(422, "max_upload_mb_override must be between 1 and 100.")
    storage_values: dict[str, Any] = {}
    if "maintenance_mode" in payload and payload["maintenance_mode"] is not None:
        storage_values["maintenance_mode"] = {"enabled": bool(payload["maintenance_mode"])}
    if "announcement" in payload:
        storage_values["announcement"] = {"text": (payload["announcement"] or "").strip()}
    if "feature_flags" in payload and payload["feature_flags"] is not None:
        storage_values["feature_flags"] = {
            str(k)[:80]: bool(v) for k, v in payload["feature_flags"].items()
        }
    if "max_upload_mb_override" in payload:
        storage_values["max_upload_mb_override"] = {"value": payload["max_upload_mb_override"]}

    async with db(u["id"]) as s:
        for key, value in storage_values.items():
            await s.execute(
                text(
                    """INSERT INTO public.platform_settings (key, value, updated_by, updated_at)
                       VALUES (:k, CAST(:v AS jsonb), :uid, now())
                       ON CONFLICT (key) DO UPDATE
                       SET value = CAST(:v AS jsonb), updated_by = :uid, updated_at = now()"""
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
