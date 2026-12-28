"""Phase 4 admin endpoints: inquiry/ticket workflows, canned responses, and v2 announcements."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...core.admin_auth import (
    require_admin_role,
    require_step_up,
    write_admin_audit,
)
from ...core.database import db
from ...core.security import CurrentUser

router = APIRouter()

InquiryWorkflowStatus = Literal[
    "new", "in_review", "need_info", "approved", "rejected", "converted"
]
TicketWorkflowStatus = Literal[
    "open", "in_progress", "awaiting_user", "resolved", "closed"
]
TicketPriority = Literal["low", "normal", "high", "urgent"]
AnnouncementSeverity = Literal["info", "warning", "critical", "success"]
AnnouncementDelivery = Literal["banner", "in_app", "both"]
AnnouncementAudience = Literal["all", "free", "pro", "business", "new_users"]

VALID_INQUIRY_TRANSITIONS: dict[str, frozenset[str]] = {
    "new": frozenset({"in_review", "need_info", "approved", "rejected", "converted"}),
    "in_review": frozenset({"need_info", "approved", "rejected", "converted"}),
    "need_info": frozenset({"in_review", "approved", "rejected", "converted"}),
    "approved": frozenset({"converted", "rejected"}),
    "rejected": frozenset({"in_review"}),
    "converted": frozenset(),
}

VALID_TICKET_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"in_progress", "awaiting_user", "resolved", "closed"}),
    "in_progress": frozenset({"open", "awaiting_user", "resolved", "closed"}),
    "awaiting_user": frozenset({"open", "in_progress", "resolved", "closed"}),
    "resolved": frozenset({"open", "in_progress", "closed"}),
    "closed": frozenset({"open"}),
}

_LEGACY_INQUIRY_MAP: dict[str, str] = {
    "new": "new",
    "under review": "in_review",
    "in_review": "in_review",
    "awaiting response": "need_info",
    "need_info": "need_info",
    "approved": "approved",
    "rejected": "rejected",
    "resolved": "converted",
    "converted": "converted",
}

_WORKFLOW_TO_LEGACY_INQUIRY: dict[str, str] = {
    "new": "New",
    "in_review": "Under review",
    "need_info": "Awaiting response",
    "approved": "Approved",
    "rejected": "Rejected",
    "converted": "Approved",
}

_CLOSED_STATUSES = frozenset({"resolved", "closed", "approved", "rejected", "converted"})
_INTERNAL_FIELDS = frozenset({"internal_notes", "assigned_to", "admin_note"})
_NEW_USER_WINDOW_DAYS = 7

INQUIRY_TEMPLATES: list[dict[str, str]] = [
    {
        "id": "need_info_seats",
        "title": "Request seat & timeline details",
        "category": "qualification",
        "body": "Thanks for reaching out about DocuMind Business. Could you share your expected seat count and target rollout date?",
    },
    {
        "id": "approved_onboarding",
        "title": "Approved for Business access",
        "category": "approval",
        "body": "Your team inquiry has been approved. We have provisioned Business access for your account so you can invite your team.",
    },
    {
        "id": "rejected_fit",
        "title": "Not a fit at this time",
        "category": "rejection",
        "body": "Thank you for your interest in DocuMind Business. We are unable to approve this request right now, but feel free to reply with additional details.",
    },
]


def _as_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _normalize_inquiry_status(row: dict[str, Any]) -> str:
    ws = row.get("workflow_status")
    if isinstance(ws, str) and ws.strip().lower() in VALID_INQUIRY_TRANSITIONS:
        return ws.strip().lower()
    legacy = str(row.get("status") or "").strip().lower()
    if legacy in _LEGACY_INQUIRY_MAP:
        return _LEGACY_INQUIRY_MAP[legacy]
    return "converted" if row.get("handled") else "new"


def validate_inquiry_transition(current: str, target: str) -> None:
    """Validate an inquiry workflow state transition."""
    curr = (current or "").strip().lower()
    tgt = (target or "").strip().lower()
    if curr not in VALID_INQUIRY_TRANSITIONS:
        raise ValueError(f"Unknown current inquiry status: {current!r}.")
    if tgt not in VALID_INQUIRY_TRANSITIONS:
        raise ValueError(f"Unknown target inquiry status: {target!r}.")
    if curr == tgt:
        return
    if tgt not in VALID_INQUIRY_TRANSITIONS[curr]:
        raise ValueError(f"Cannot transition inquiry from {curr!r} to {tgt!r}.")


def validate_ticket_transition(current: str, target: str) -> None:
    """Validate a support ticket workflow state transition."""
    curr = (current or "").strip().lower()
    tgt = (target or "").strip().lower()
    if curr not in VALID_TICKET_TRANSITIONS:
        raise ValueError(f"Unknown current ticket status: {current!r}.")
    if tgt not in VALID_TICKET_TRANSITIONS:
        raise ValueError(f"Unknown target ticket status: {target!r}.")
    if curr == tgt:
        return
    if tgt not in VALID_TICKET_TRANSITIONS[curr]:
        raise ValueError(f"Cannot transition ticket from {curr!r} to {tgt!r}.")


def compute_sla_badge(
    created_at: datetime | str | None,
    status: str | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute SLA badge state from item creation time and current status."""
    current = _as_utc(now) or datetime.now(UTC)
    created = _as_utc(created_at) or current
    age_hours = round(max(0.0, (current - created).total_seconds() / 3600.0), 2)
    norm_status = (status or "").strip().lower()
    if norm_status in _CLOSED_STATUSES:
        return {"age_hours": age_hours, "state": "closed"}
    if age_hours >= 48.0:
        return {"age_hours": age_hours, "state": "overdue"}
    if age_hours >= 24.0:
        return {"age_hours": age_hours, "state": "due_soon"}
    return {"age_hours": age_hours, "state": "ok"}


def announcement_is_active(
    row: dict[str, Any],
    now: datetime | None = None,
) -> bool:
    """Return True iff an announcement is unarchived and within its schedule window."""
    if row.get("archived_at") is not None:
        return False
    current = _as_utc(now) or datetime.now(UTC)
    starts = _as_utc(row.get("starts_at"))
    ends = _as_utc(row.get("ends_at"))
    if starts is not None and current < starts:
        return False
    if ends is not None and current >= ends:
        return False
    return True


def announcement_matches_user(
    row: dict[str, Any],
    plan: str,
    is_new_user: bool,
) -> bool:
    """Return True iff an announcement's audience matches the user."""
    audience = str(row.get("audience") or "all").strip().lower()
    norm_plan = str(plan or "free").strip().lower()
    if audience == "all":
        return True
    if audience == "new_users":
        return bool(is_new_user)
    if audience in {"free", "pro", "business"}:
        return norm_plan == audience
    return False


def strip_internal_fields(row: dict[str, Any]) -> dict[str, Any]:
    """Strip internal-only admin fields before returning rows to end users."""
    return {k: v for k, v in row.items() if k not in _INTERNAL_FIELDS}


async def _fetch_session_step_up(s: Any, u: dict) -> datetime | None:
    row = await s.one(
        "SELECT admin_step_up_at FROM public.sessions WHERE id = :sid AND user_id = :uid",
        sid=u.get("sid"),
        uid=u["id"],
    )
    return row.get("admin_step_up_at") if row else None


def _append_internal_note(
    existing: Any,
    author_id: Any,
    note: str | None,
) -> list[dict[str, Any]]:
    notes: list[dict[str, Any]] = []
    if isinstance(existing, list):
        notes = list(existing)
    elif isinstance(existing, str):
        try:
            parsed = json.loads(existing)
            if isinstance(parsed, list):
                notes = list(parsed)
        except json.JSONDecodeError:
            notes = []
    text = (note or "").strip()
    if text:
        notes.append(
            {
                "author_id": str(author_id),
                "body": text,
                "created_at": datetime.now(UTC).isoformat(),
            }
        )
    return notes


class InquiryWorkflowBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow_status: InquiryWorkflowStatus | None = None
    assigned_to: UUID | None = None
    internal_note: str | None = Field(default=None, max_length=1500, pattern=r"^[^\x00]*$")
    reply_template: str | None = Field(default=None, max_length=120, pattern=r"^[^\x00]*$")
    response: str | None = Field(default=None, max_length=1500, pattern=r"^[^\x00]*$")
    sla_due_at: datetime | None = None


class ApproveGrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seats: int = Field(ge=1, le=10000)
    days: int = Field(ge=1, le=365)
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class TicketWorkflowBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: TicketWorkflowStatus | None = None
    assigned_to: UUID | None = None
    priority: TicketPriority | None = None
    internal_note: str | None = Field(default=None, max_length=1500, pattern=r"^[^\x00]*$")
    reply: str | None = Field(default=None, max_length=4000, pattern=r"^[^\x00]*$")
    sla_due_at: datetime | None = None


class CannedResponseCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00]*$")
    category: str = Field(default="general", min_length=1, max_length=60, pattern=r"^[^\x00]*$")
    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")


class CannedResponsePatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"^[^\x00]*$")
    category: str | None = Field(default=None, min_length=1, max_length=60, pattern=r"^[^\x00]*$")
    body: str | None = Field(default=None, min_length=1, max_length=4000, pattern=r"^[^\x00]*$")


class AnnouncementV2CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=140, pattern=r"^[^\x00]*$")
    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]*$")
    severity: AnnouncementSeverity = "info"
    delivery: AnnouncementDelivery = "both"
    audience: AnnouncementAudience = "all"
    pinned: bool = False
    starts_at: datetime | None = None
    ends_at: datetime | None = None


class AnnouncementV2PatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=140, pattern=r"^[^\x00]*$")
    body: str | None = Field(default=None, min_length=1, max_length=4000, pattern=r"^[^\x00]*$")
    severity: AnnouncementSeverity | None = None
    delivery: AnnouncementDelivery | None = None
    audience: AnnouncementAudience | None = None
    pinned: bool | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None


# ---------------------------------------------------------------------------
# Team Inquiries Workflows
# ---------------------------------------------------------------------------


@router.get("/admin/inquiries/templates")
async def list_inquiry_templates(u: CurrentUser) -> dict:
    """Return built-in inquiry reply templates (support+)."""
    require_admin_role(u, "support")
    return {"items": INQUIRY_TEMPLATES}


@router.patch("/admin/inquiries/{iid}/workflow")
async def update_inquiry_workflow(
    iid: UUID,
    body: InquiryWorkflowBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Update inquiry workflow state, assignee, internal notes, and reply template."""
    require_admin_role(u, "support")
    async with db(u["id"]) as s:
        existing = await s.one(
            """SELECT id, user_id, status, workflow_status, handled,
                      assigned_to, internal_notes, response, created_at, sla_due_at
               FROM public.team_inquiries
               WHERE id = :iid
               FOR UPDATE""",
            iid=iid,
        )
        if not existing:
            raise HTTPException(404, "Inquiry not found.")

        current_ws = _normalize_inquiry_status(existing)
        next_ws = body.workflow_status or current_ws
        try:
            validate_inquiry_transition(current_ws, next_ws)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

        notes = _append_internal_note(
            existing.get("internal_notes"), u["id"], body.internal_note
        )
        assigned_to = (
            body.assigned_to if body.assigned_to is not None else existing.get("assigned_to")
        )
        sla_due_at = (
            body.sla_due_at if body.sla_due_at is not None else existing.get("sla_due_at")
        )

        response_text = existing.get("response")
        if body.response is not None:
            response_text = body.response.strip() or None
        elif body.reply_template:
            tpl = next(
                (t for t in INQUIRY_TEMPLATES if t["id"] == body.reply_template), None
            )
            if tpl:
                response_text = tpl["body"]

        legacy_status = _WORKFLOW_TO_LEGACY_INQUIRY.get(next_ws, "Under review")
        handled = next_ws in {"approved", "rejected", "converted"}

        updated = await s.one(
            """UPDATE public.team_inquiries
               SET workflow_status = :ws,
                   status = :legacy_status,
                   handled = :handled,
                   assigned_to = :assigned_to,
                   internal_notes = CAST(:notes AS jsonb),
                   response = :response,
                   sla_due_at = :sla_due_at
               WHERE id = :iid
               RETURNING id, user_id, workflow_status, status, handled,
                         assigned_to, internal_notes, response, created_at, sla_due_at""",
            iid=iid,
            ws=next_ws,
            legacy_status=legacy_status,
            handled=handled,
            assigned_to=assigned_to,
            notes=json.dumps(notes),
            response=response_text,
            sla_due_at=sla_due_at,
        )

        await write_admin_audit(
            s,
            u,
            request,
            "inquiry.workflow.update",
            target_id=str(iid),
            before_state={"workflow_status": current_ws},
            after_state={
                "workflow_status": next_ws,
                "assigned_to": str(assigned_to) if assigned_to else None,
                "note_added": bool((body.internal_note or "").strip()),
                "reply_template": body.reply_template,
            },
        )

    result = updated or {
        "id": str(iid),
        "workflow_status": next_ws,
        "handled": handled,
        "assigned_to": str(assigned_to) if assigned_to else None,
    }
    return {
        "ok": True,
        "inquiry": result,
        "sla": compute_sla_badge(result.get("created_at"), next_ws),
    }


@router.post("/admin/inquiries/{iid}/approve-grant")
async def approve_and_grant_inquiry(
    iid: UUID,
    body: ApproveGrantBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Convert an inquiry and grant Business access (admin+ and step-up required)."""
    require_admin_role(u, "admin")
    expiry = datetime.now(UTC) + timedelta(days=body.days)
    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        existing = await s.one(
            """SELECT id, user_id, status, workflow_status, handled
               FROM public.team_inquiries
               WHERE id = :iid
               FOR UPDATE""",
            iid=iid,
        )
        if not existing:
            raise HTTPException(404, "Inquiry not found.")

        current_ws = _normalize_inquiry_status(existing)
        if current_ws == "converted":
            raise HTTPException(409, "Business access was already granted for this inquiry.")
        try:
            validate_inquiry_transition(current_ws, "converted")
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

        target_uid = existing["user_id"]
        acct = await s.one(
            "SELECT plan FROM public.dm_business_accounts() WHERE id = :uid",
            uid=target_uid,
        )
        expected_plan = (acct.get("plan") if acct else None) or "Free"

        grant_res = await s.one(
            "SELECT public.dm_access(:target, :expected, 'Business', :expiry) AS status",
            target=target_uid,
            expected=expected_plan,
            expiry=expiry,
        )
        if not grant_res or grant_res.get("status") != "ok":
            raise HTTPException(409, "Could not grant Business access.")

        await s.rows(
            """UPDATE public.team_inquiries
               SET workflow_status = 'converted',
                   status = 'Approved',
                   handled = true
               WHERE id = :iid""",
            iid=iid,
        )

        await write_admin_audit(
            s,
            u,
            request,
            "inquiry.approve_grant",
            target_id=str(iid),
            before_state={"workflow_status": current_ws, "plan": expected_plan},
            after_state={
                "workflow_status": "converted",
                "plan": "Business",
                "seats": body.seats,
                "days": body.days,
                "expires_at": expiry.isoformat(),
                "target_user_id": str(target_uid),
            },
            reason=(body.reason or "").strip() or None,
        )

    return {
        "ok": True,
        "id": str(iid),
        "workflow_status": "converted",
        "plan": "Business",
        "seats": body.seats,
        "days": body.days,
        "expires_at": expiry.isoformat(),
    }


# ---------------------------------------------------------------------------
# Support Ticket Workflows
# ---------------------------------------------------------------------------


@router.patch("/admin/tickets/{tid}/workflow")
async def update_ticket_workflow(
    tid: UUID,
    body: TicketWorkflowBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Update ticket status (incl. reopen), assignee, priority, and internal notes."""
    require_admin_role(u, "support")
    async with db(u["id"]) as s:
        existing = await s.one(
            """SELECT id, user_id, status, priority, assigned_to,
                      internal_notes, first_response_at, created_at, sla_due_at
               FROM public.support_tickets
               WHERE id = :tid
               FOR UPDATE""",
            tid=tid,
        )
        if not existing:
            raise HTTPException(404, "Ticket not found.")

        current_status = str(existing.get("status") or "open").strip().lower()
        next_status = body.status or current_status
        try:
            validate_ticket_transition(current_status, next_status)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

        notes = _append_internal_note(
            existing.get("internal_notes"), u["id"], body.internal_note
        )
        assigned_to = (
            body.assigned_to if body.assigned_to is not None else existing.get("assigned_to")
        )
        priority = body.priority or existing.get("priority") or "normal"
        sla_due_at = (
            body.sla_due_at if body.sla_due_at is not None else existing.get("sla_due_at")
        )
        reply_text = (body.reply or "").strip() or None
        first_response_at = existing.get("first_response_at")
        if reply_text and first_response_at is None:
            first_response_at = datetime.now(UTC)

        updated = await s.one(
            """UPDATE public.support_tickets
               SET status = :status,
                   priority = :priority,
                   assigned_to = :assigned_to,
                   internal_notes = CAST(:notes AS jsonb),
                   first_response_at = :first_response_at,
                   sla_due_at = :sla_due_at,
                   updated_at = now()
               WHERE id = :tid
               RETURNING id, user_id, status, priority, assigned_to,
                         internal_notes, first_response_at, created_at, updated_at, sla_due_at""",
            tid=tid,
            status=next_status,
            priority=priority,
            assigned_to=assigned_to,
            notes=json.dumps(notes),
            first_response_at=first_response_at,
            sla_due_at=sla_due_at,
        )

        # Public replies go to ticket_replies; internal_note NEVER leaves internal_notes.
        if reply_text:
            await s.rows(
                """INSERT INTO public.ticket_replies (ticket_id, from_admin, message)
                   VALUES (:tid, true, :message)""",
                tid=tid,
                message=reply_text,
            )

        await write_admin_audit(
            s,
            u,
            request,
            "ticket.workflow.update",
            target_id=str(tid),
            before_state={"status": current_status, "priority": existing.get("priority")},
            after_state={
                "status": next_status,
                "priority": priority,
                "assigned_to": str(assigned_to) if assigned_to else None,
                "internal_note_added": bool((body.internal_note or "").strip()),
                "public_reply_sent": bool(reply_text),
            },
        )

    result = updated or {
        "id": str(tid),
        "status": next_status,
        "priority": priority,
        "assigned_to": str(assigned_to) if assigned_to else None,
    }
    return {
        "ok": True,
        "ticket": result,
        "sla": compute_sla_badge(result.get("created_at"), next_status),
    }


# ---------------------------------------------------------------------------
# Canned Responses CRUD
# ---------------------------------------------------------------------------


@router.get("/admin/canned-responses")
async def list_canned_responses(
    u: CurrentUser,
    category: str | None = Query(default=None, max_length=60),
) -> dict:
    """List admin canned responses (support+)."""
    require_admin_role(u, "support")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, title, category, body, created_by, created_at, updated_at
               FROM public.admin_canned_responses
               WHERE (CAST(:category AS text) IS NULL OR category = :category)
               ORDER BY category, title, created_at DESC""",
            category=category,
        )
    return {"items": rows}


@router.post("/admin/canned-responses", status_code=201)
async def create_canned_response(
    body: CannedResponseCreateBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Create a canned response (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        created = await s.one(
            """INSERT INTO public.admin_canned_responses (title, category, body, created_by)
               VALUES (:title, :category, :body, :uid)
               RETURNING id, title, category, body, created_by, created_at, updated_at""",
            title=body.title.strip(),
            category=body.category.strip(),
            body=body.body.strip(),
            uid=u["id"],
        )
        await write_admin_audit(
            s,
            u,
            request,
            "canned_response.create",
            target_id=str(created["id"]) if created else None,
            after_state={"title": body.title.strip(), "category": body.category.strip()},
        )
    return {"ok": True, "item": created}


@router.patch("/admin/canned-responses/{cid}")
async def update_canned_response(
    cid: UUID,
    body: CannedResponsePatchBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Update a canned response (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        existing = await s.one(
            "SELECT id, title, category, body FROM public.admin_canned_responses WHERE id = :cid",
            cid=cid,
        )
        if not existing:
            raise HTTPException(404, "Canned response not found.")
        next_title = body.title.strip() if body.title is not None else existing["title"]
        next_category = (
            body.category.strip() if body.category is not None else existing["category"]
        )
        next_body = body.body.strip() if body.body is not None else existing["body"]
        updated = await s.one(
            """UPDATE public.admin_canned_responses
               SET title = :title, category = :category, body = :body, updated_at = now()
               WHERE id = :cid
               RETURNING id, title, category, body, created_by, created_at, updated_at""",
            cid=cid,
            title=next_title,
            category=next_category,
            body=next_body,
        )
        await write_admin_audit(
            s,
            u,
            request,
            "canned_response.update",
            target_id=str(cid),
            after_state={"title": next_title, "category": next_category},
        )
    return {"ok": True, "item": updated}


@router.delete("/admin/canned-responses/{cid}")
async def delete_canned_response(
    cid: UUID,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Delete a canned response (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        deleted = await s.one(
            "DELETE FROM public.admin_canned_responses WHERE id = :cid RETURNING id",
            cid=cid,
        )
        if not deleted:
            raise HTTPException(404, "Canned response not found.")
        await write_admin_audit(
            s,
            u,
            request,
            "canned_response.delete",
            target_id=str(cid),
        )
    return {"ok": True, "id": str(cid)}


# ---------------------------------------------------------------------------
# Announcements v2 (Admin + Authenticated User)
# ---------------------------------------------------------------------------


@router.get("/admin/announcements/v2")
async def list_announcements_v2(
    u: CurrentUser,
    include_archived: bool = Query(default=False),
) -> dict:
    """List v2 announcements for administrators (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, title, body, severity, delivery, audience, pinned,
                      starts_at, ends_at, archived_at, created_by, created_at
               FROM public.admin_announcements
               WHERE (:include_archived OR archived_at IS NULL)
               ORDER BY pinned DESC, created_at DESC""",
            include_archived=include_archived,
        )
    now = datetime.now(UTC)
    items = [
        {
            "id": str(r["id"]) if r.get("id") is not None else None,
            "title": r.get("title"),
            "body": r.get("body"),
            "severity": r.get("severity"),
            "delivery": r.get("delivery"),
            "audience": r.get("audience"),
            "pinned": bool(r.get("pinned")),
            "starts_at": r.get("starts_at"),
            "ends_at": r.get("ends_at"),
            "archived_at": r.get("archived_at"),
            "created_by": str(r["created_by"]) if r.get("created_by") is not None else None,
            "created_at": r.get("created_at"),
            "active": announcement_is_active(r, now=now),
        }
        for r in rows
    ]
    return {"items": items}


@router.post("/admin/announcements/v2", status_code=201)
async def create_announcement_v2(
    body: AnnouncementV2CreateBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Create a v2 announcement with severity, delivery, audience, and schedule (admin+)."""
    require_admin_role(u, "admin")
    starts = _as_utc(body.starts_at)
    ends = _as_utc(body.ends_at)
    if starts is not None and ends is not None and ends <= starts:
        raise HTTPException(422, "ends_at must be after starts_at.")
    async with db(u["id"]) as s:
        created = await s.one(
            """INSERT INTO public.admin_announcements (
                   title, body, severity, delivery, audience, pinned,
                   starts_at, ends_at, created_by
               ) VALUES (
                   :title, :body, :severity, :delivery, :audience, :pinned,
                   :starts_at, :ends_at, :uid
               )
               RETURNING id, title, body, severity, delivery, audience, pinned,
                         starts_at, ends_at, archived_at, created_by, created_at""",
            title=body.title.strip(),
            body=body.body.strip(),
            severity=body.severity,
            delivery=body.delivery,
            audience=body.audience,
            pinned=body.pinned,
            starts_at=starts,
            ends_at=ends,
            uid=u["id"],
        )
        await write_admin_audit(
            s,
            u,
            request,
            "announcement_v2.create",
            target_id=str(created["id"]) if created else None,
            after_state={
                "title": body.title.strip(),
                "severity": body.severity,
                "delivery": body.delivery,
                "audience": body.audience,
                "pinned": body.pinned,
            },
        )
    return {"ok": True, "item": created}


@router.patch("/admin/announcements/v2/{aid}")
async def update_announcement_v2(
    aid: UUID,
    body: AnnouncementV2PatchBody,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Update a v2 announcement (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        existing = await s.one(
            """SELECT id, title, body, severity, delivery, audience, pinned,
                      starts_at, ends_at, archived_at
               FROM public.admin_announcements
               WHERE id = :aid""",
            aid=aid,
        )
        if not existing:
            raise HTTPException(404, "Announcement not found.")
        next_starts = (
            _as_utc(body.starts_at)
            if body.starts_at is not None
            else _as_utc(existing.get("starts_at"))
        )
        next_ends = (
            _as_utc(body.ends_at)
            if body.ends_at is not None
            else _as_utc(existing.get("ends_at"))
        )
        if next_starts is not None and next_ends is not None and next_ends <= next_starts:
            raise HTTPException(422, "ends_at must be after starts_at.")

        updated = await s.one(
            """UPDATE public.admin_announcements
               SET title = :title,
                   body = :body,
                   severity = :severity,
                   delivery = :delivery,
                   audience = :audience,
                   pinned = :pinned,
                   starts_at = :starts_at,
                   ends_at = :ends_at
               WHERE id = :aid
               RETURNING id, title, body, severity, delivery, audience, pinned,
                         starts_at, ends_at, archived_at, created_by, created_at""",
            aid=aid,
            title=body.title.strip() if body.title is not None else existing["title"],
            body=body.body.strip() if body.body is not None else existing["body"],
            severity=body.severity or existing["severity"],
            delivery=body.delivery or existing["delivery"],
            audience=body.audience or existing["audience"],
            pinned=body.pinned if body.pinned is not None else bool(existing["pinned"]),
            starts_at=next_starts,
            ends_at=next_ends,
        )
        await write_admin_audit(
            s,
            u,
            request,
            "announcement_v2.update",
            target_id=str(aid),
            after_state={"severity": updated.get("severity") if updated else body.severity},
        )
    return {"ok": True, "item": updated}


@router.post("/admin/announcements/v2/{aid}/archive")
async def archive_announcement_v2(
    aid: UUID,
    request: Request,
    u: CurrentUser,
) -> dict:
    """Archive a v2 announcement so it is no longer shown to users (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        archived = await s.one(
            """UPDATE public.admin_announcements
               SET archived_at = coalesce(archived_at, now())
               WHERE id = :aid
               RETURNING id, archived_at""",
            aid=aid,
        )
        if not archived:
            raise HTTPException(404, "Announcement not found.")
        await write_admin_audit(
            s,
            u,
            request,
            "announcement_v2.archive",
            target_id=str(aid),
        )
    return {"ok": True, "id": str(aid), "archived_at": archived.get("archived_at")}


@router.get("/announcements/active")
async def get_active_announcements(u: CurrentUser) -> dict:
    """Return active, non-archived, non-dismissed announcements matching the user."""
    now = datetime.now(UTC)
    async with db(u["id"]) as s:
        acct = await s.one(
            """SELECT coalesce(public.dm_notice_audience(), 'Free') AS plan,
                      created_at
               FROM public.users
               WHERE id = :uid""",
            uid=u["id"],
        )
        rows = await s.rows(
            """SELECT a.id, a.title, a.body, a.severity, a.delivery, a.audience,
                      a.pinned, a.starts_at, a.ends_at, a.archived_at, a.created_at
               FROM public.admin_announcements a
               LEFT JOIN public.announcement_dismissals d
                 ON d.announcement_id = a.id AND d.user_id = :uid
               WHERE a.archived_at IS NULL
                 AND d.user_id IS NULL
               ORDER BY a.pinned DESC, a.created_at DESC""",
            uid=u["id"],
        )

    plan = (acct.get("plan") if acct else None) or "Free"
    created_at = _as_utc(acct.get("created_at")) if acct else None
    is_new_user = (
        created_at is not None
        and (now - created_at).total_seconds() <= _NEW_USER_WINDOW_DAYS * 86400
    )

    items = [
        strip_internal_fields(r)
        for r in rows
        if announcement_is_active(r, now=now)
        and announcement_matches_user(r, plan, is_new_user)
    ]
    return {"items": items}


@router.post("/announcements/{aid}/dismiss")
async def dismiss_announcement(aid: UUID, u: CurrentUser) -> dict:
    """Dismiss an announcement for the current authenticated user."""
    async with db(u["id"]) as s:
        exists = await s.one(
            "SELECT id FROM public.admin_announcements WHERE id = :aid",
            aid=aid,
        )
        if not exists:
            raise HTTPException(404, "Announcement not found.")
        await s.rows(
            """INSERT INTO public.announcement_dismissals (announcement_id, user_id)
               VALUES (:aid, :uid)
               ON CONFLICT (announcement_id, user_id) DO NOTHING""",
            aid=aid,
            uid=u["id"],
        )
    return {"ok": True, "id": str(aid)}
