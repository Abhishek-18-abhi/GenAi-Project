"""Phase 2 admin endpoints: dashboard KPIs, user detail, internal notes, reveal-email, and bulk ops."""

from __future__ import annotations

import csv
import io
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...core.admin_auth import (
    mask_email_hint,
    require_admin_role,
    require_step_up,
    write_admin_audit,
)
from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser

router = APIRouter()

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def compute_period_delta(current: float | int, previous: float | int) -> dict[str, Any]:
    """Compute period-over-period delta dictionary.

    Returns delta_pct=0.0 when both are 0, and None when previous==0 and current!=0.
    """
    if previous == 0:
        delta_pct: float | None = 0.0 if current == 0 else None
    else:
        delta_pct = round(((current - previous) / previous) * 100.0, 2)
    return {
        "current": current,
        "previous": previous,
        "delta_pct": delta_pct,
    }


def safe_csv_value(val: Any) -> str:
    """Neutralize CSV formula injection (OWASP CWE-1236) after NFKC normalization."""
    if val is None:
        return ""
    raw = str(val)
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFKC", raw)
    stripped = normalized.lstrip()
    if (
        raw.startswith(_FORMULA_PREFIXES)
        or normalized.startswith(_FORMULA_PREFIXES)
        or (stripped and stripped.startswith(_FORMULA_PREFIXES))
    ):
        return "'" + raw
    return raw


class NoteCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00]*$")


class BulkExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_ids: list[UUID] = Field(min_length=1, max_length=200)
    mask_emails: bool = True


class BulkTempProBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_ids: list[UUID] = Field(min_length=1, max_length=50)
    days: int = Field(ge=1, le=365)
    reason: str = Field(min_length=1, max_length=240, pattern=r"^[^\x00]*$")


async def _fetch_session_step_up(s: Any, u: dict) -> datetime | None:
    row = await s.one(
        "SELECT admin_step_up_at FROM public.sessions WHERE id = :sid AND user_id = :uid",
        sid=u.get("sid"),
        uid=u["id"],
    )
    return row.get("admin_step_up_at") if row else None


@router.get("/admin/dashboard/kpis")
async def dashboard_kpis(
    u: CurrentUser,
    days: int = Query(default=30, ge=1, le=366),
    start: date | None = None,
    end: date | None = None,
) -> dict:
    """Aggregate KPIs and time-series for the admin dashboard (zero doc/chat text)."""
    require_admin_role(u, "viewer")
    if (start is None) != (end is None):
        raise HTTPException(422, "Provide both start and end dates.")
    end = end or datetime.now(UTC).date()
    start = start or (end - timedelta(days=days - 1))
    if end < start:
        raise HTTPException(422, "End date must be on or after start date.")
    span = (end - start).days
    if span > 365:
        raise HTTPException(422, "Date range cannot exceed 366 days.")

    period_days = span + 1
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=period_days - 1)
    dau_day = end
    wau_start = end - timedelta(days=6)
    mau_start = end - timedelta(days=29)
    prev_dau_day = prev_end
    prev_wau_start = prev_end - timedelta(days=6)
    prev_mau_start = prev_end - timedelta(days=29)

    billing_enabled = bool(settings.billing_enabled)

    async with db(u["id"]) as s:
        counts = await s.one(
            """WITH accounts AS MATERIALIZED (
                SELECT id, plan, suspended,
                    (created_at AT TIME ZONE 'UTC')::date AS registered,
                    (last_active_at AT TIME ZONE 'UTC')::date AS last_seen
                FROM public.dm_business_accounts()
            )
            SELECT
                count(*)::int AS total_users,
                count(*) FILTER (WHERE registered <= :prev_end)::int AS prev_total_users,
                count(*) FILTER (WHERE registered BETWEEN :start AND :end)::int AS new_regs,
                count(*) FILTER (WHERE registered BETWEEN :prev_start AND :prev_end)::int AS prev_new_regs,
                count(*) FILTER (WHERE NOT suspended AND last_seen = :dau_day)::int AS dau,
                count(*) FILTER (WHERE NOT suspended AND last_seen = :prev_dau_day)::int AS prev_dau,
                count(*) FILTER (WHERE NOT suspended AND last_seen BETWEEN :wau_start AND :end)::int AS wau,
                count(*) FILTER (WHERE NOT suspended AND last_seen BETWEEN :prev_wau_start AND :prev_end)::int AS prev_wau,
                count(*) FILTER (WHERE NOT suspended AND last_seen BETWEEN :mau_start AND :end)::int AS mau,
                count(*) FILTER (WHERE NOT suspended AND last_seen BETWEEN :prev_mau_start AND :prev_end)::int AS prev_mau,
                count(*) FILTER (WHERE plan = 'Free')::int AS plan_free,
                count(*) FILTER (WHERE plan = 'Pro')::int AS plan_pro,
                count(*) FILTER (WHERE plan = 'Business')::int AS plan_business,
                count(*) FILTER (WHERE suspended)::int AS suspended_accounts
            FROM accounts""",
            start=start,
            end=end,
            prev_start=prev_start,
            prev_end=prev_end,
            dau_day=dau_day,
            prev_dau_day=prev_dau_day,
            wau_start=wau_start,
            prev_wau_start=prev_wau_start,
            mau_start=mau_start,
            prev_mau_start=prev_mau_start,
        ) or {}

        usage_agg = await s.one(
            """SELECT
                coalesce((SELECT count(*)::int FROM public.documents
                          WHERE (created_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end), 0) AS docs_curr,
                coalesce((SELECT count(*)::int FROM public.documents
                          WHERE (created_at AT TIME ZONE 'UTC')::date BETWEEN :prev_start AND :prev_end), 0) AS docs_prev,
                coalesce((SELECT count(*)::int FROM public.messages
                          WHERE role = 'user'
                            AND (created_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end), 0) AS q_curr,
                coalesce((SELECT count(*)::int FROM public.messages
                          WHERE role = 'user'
                            AND (created_at AT TIME ZONE 'UTC')::date BETWEEN :prev_start AND :prev_end), 0) AS q_prev,
                coalesce((SELECT count(DISTINCT d.user_id)::int FROM public.documents d
                          JOIN public.dm_business_accounts() usr ON usr.id = d.user_id
                          WHERE (usr.created_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end), 0) AS act_curr,
                coalesce((SELECT count(DISTINCT d.user_id)::int FROM public.documents d
                          JOIN public.dm_business_accounts() usr ON usr.id = d.user_id
                          WHERE (usr.created_at AT TIME ZONE 'UTC')::date BETWEEN :prev_start AND :prev_end), 0) AS act_prev""",
            start=start,
            end=end,
            prev_start=prev_start,
            prev_end=prev_end,
        ) or {}

        support_agg = await s.one(
            """SELECT
                coalesce(count(*) FILTER (WHERE status IN ('open', 'in_progress', 'awaiting_user'))::int, 0) AS open_tickets,
                coalesce(max(extract(epoch FROM (now() - created_at)) / 3600.0)
                    FILTER (WHERE status IN ('open', 'in_progress', 'awaiting_user')), 0.0)::float AS oldest_ticket_age_hours,
                coalesce(count(*) FILTER (
                    WHERE status IN ('open', 'in_progress', 'awaiting_user')
                      AND created_at < now() - interval '24 hours'
                )::int, 0) AS tickets_over_24h,
                coalesce((
                    SELECT avg(extract(epoch FROM (r.first_reply - t.created_at)) / 3600.0)::float
                    FROM public.support_tickets t
                    JOIN (
                        SELECT ticket_id, min(created_at) AS first_reply
                        FROM public.ticket_replies
                        WHERE from_admin
                        GROUP BY ticket_id
                    ) r ON r.ticket_id = t.id
                    WHERE (t.created_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end
                ), 0.0)::float AS first_response_hours
            FROM public.support_tickets""",
            start=start,
            end=end,
        ) or {}

        attention_counts = await s.one(
            """SELECT
                coalesce((
                    SELECT count(*)::int
                    FROM public.dm_business_accounts()
                    WHERE complimentary
                      AND period_end IS NOT NULL
                      AND period_end > now()
                      AND period_end <= now() + interval '7 days'
                ), 0) AS grants_expiring_7d,
                coalesce((
                    SELECT count(*)::int
                    FROM public.team_inquiries
                    WHERE NOT handled AND assigned_to IS NULL
                ), 0) AS unassigned_inquiries"""
        ) or {}

        inquiry_rows = await s.rows(
            """SELECT coalesce(status, CASE WHEN handled THEN 'Resolved' ELSE 'New' END) AS status,
                      count(*)::int AS cnt
               FROM public.team_inquiries
               GROUP BY 1"""
        )

        reg_rows = await s.rows(
            """SELECT (created_at AT TIME ZONE 'UTC')::date AS dt, count(*)::int AS cnt
               FROM public.dm_business_accounts()
               WHERE (created_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end
               GROUP BY 1 ORDER BY 1""",
            start=start,
            end=end,
        )

        active_rows = await s.rows(
            """SELECT (last_active_at AT TIME ZONE 'UTC')::date AS dt, count(*)::int AS cnt
               FROM public.dm_business_accounts()
               WHERE NOT suspended
                 AND (last_active_at AT TIME ZONE 'UTC')::date BETWEEN :start AND :end
               GROUP BY 1 ORDER BY 1""",
            start=start,
            end=end,
        )

        tickets_over_24h_rows = await s.rows(
            """SELECT id, subject, category, priority,
                      round((extract(epoch FROM (now() - created_at)) / 3600.0)::numeric, 1)::float AS age_hours
               FROM public.support_tickets
               WHERE status IN ('open', 'in_progress', 'awaiting_user')
                 AND created_at < now() - interval '24 hours'
               ORDER BY created_at ASC
               LIMIT 5"""
        )

        grants_expiring_7d_rows = await s.rows(
            """SELECT id AS user_id, email, plan, period_end
               FROM public.dm_business_accounts()
               WHERE complimentary
                 AND period_end IS NOT NULL
                 AND period_end > now()
                 AND period_end <= now() + interval '7 days'
               ORDER BY period_end ASC
               LIMIT 5"""
        )

        unassigned_inquiries_rows = await s.rows(
            """SELECT id, organization, team_size, created_at
               FROM public.team_inquiries
               WHERE NOT handled AND assigned_to IS NULL
               ORDER BY created_at ASC
               LIMIT 5"""
        )

    new_curr = int(counts.get("new_regs") or 0)
    new_prev = int(counts.get("prev_new_regs") or 0)
    act_curr = int(usage_agg.get("act_curr") or 0)
    act_prev = int(usage_agg.get("act_prev") or 0)
    act_rate_curr = round((act_curr / new_curr) * 100.0, 2) if new_curr > 0 else 0.0
    act_rate_prev = round((act_prev / new_prev) * 100.0, 2) if new_prev > 0 else 0.0

    plan_free = int(counts.get("plan_free") or 0)
    plan_pro = int(counts.get("plan_pro") or 0)
    plan_business = int(counts.get("plan_business") or 0)

    reg_map = {str(r["dt"]): int(r["cnt"]) for r in reg_rows}
    act_map = {str(r["dt"]): int(r["cnt"]) for r in active_rows}
    date_list = [start + timedelta(days=i) for i in range(period_days)]

    series = {
        "registrations": [
            {"date": d.isoformat(), "count": reg_map.get(d.isoformat(), 0)}
            for d in date_list
        ],
        "active_users": [
            {"date": d.isoformat(), "count": act_map.get(d.isoformat(), 0)}
            for d in date_list
        ],
        "plan_stack": [
            {"plan": "Free", "count": plan_free},
            {"plan": "Pro", "count": plan_pro},
            {"plan": "Business", "count": plan_business},
        ],
    }

    inquiries_by_status = {str(r["status"]): int(r["cnt"]) for r in inquiry_rows}

    return {
        "range": {"start": start.isoformat(), "end": end.isoformat(), "days": period_days},
        "billing_enabled": billing_enabled,
        "billing_notice": None
        if billing_enabled
        else "Billing is currently disabled; conversions are reported as 0.",
        "kpis": {
            "registered_users": compute_period_delta(
                int(counts.get("total_users") or 0),
                int(counts.get("prev_total_users") or 0),
            ),
            "new_registrations": compute_period_delta(new_curr, new_prev),
            "dau": compute_period_delta(
                int(counts.get("dau") or 0), int(counts.get("prev_dau") or 0)
            ),
            "wau": compute_period_delta(
                int(counts.get("wau") or 0), int(counts.get("prev_wau") or 0)
            ),
            "mau": compute_period_delta(
                int(counts.get("mau") or 0), int(counts.get("prev_mau") or 0)
            ),
            "activation_count": compute_period_delta(act_curr, act_prev),
            "activation_rate": compute_period_delta(act_rate_curr, act_rate_prev),
            "documents_uploaded": compute_period_delta(
                int(usage_agg.get("docs_curr") or 0),
                int(usage_agg.get("docs_prev") or 0),
            ),
            "questions_asked": compute_period_delta(
                int(usage_agg.get("q_curr") or 0),
                int(usage_agg.get("q_prev") or 0),
            ),
            "free_to_paid_conversions": compute_period_delta(0, 0),
            "plan_distribution": {
                "Free": plan_free,
                "Pro": plan_pro,
                "Business": plan_business,
            },
            "open_tickets": int(support_agg.get("open_tickets") or 0),
            "oldest_ticket_age_hours": round(
                float(support_agg.get("oldest_ticket_age_hours") or 0.0), 2
            ),
            "inquiries_by_status": inquiries_by_status,
            "ticket_first_response_hours": round(
                float(support_agg.get("first_response_hours") or 0.0), 2
            ),
        },
        "needs_attention": {
            "tickets_over_24h": {
                "count": int(support_agg.get("tickets_over_24h") or 0),
                "items": [
                    {
                        "id": str(r["id"]),
                        "subject": r.get("subject"),
                        "category": r.get("category"),
                        "age_hours": round(float(r.get("age_hours") or 0.0), 1),
                        "priority": r.get("priority"),
                    }
                    for r in tickets_over_24h_rows[:5]
                ],
            },
            "grants_expiring_7d": {
                "count": int(attention_counts.get("grants_expiring_7d") or 0),
                "items": [
                    {
                        "user_id": str(r["user_id"]),
                        "email": mask_email_hint(r.get("email")),
                        "plan": r.get("plan"),
                        "period_end": r.get("period_end"),
                    }
                    for r in grants_expiring_7d_rows[:5]
                ],
            },
            "suspended_accounts": int(counts.get("suspended_accounts") or 0),
            "unassigned_inquiries": {
                "count": int(attention_counts.get("unassigned_inquiries") or 0),
                "items": [
                    {
                        "id": str(r["id"]),
                        "organization": r.get("organization"),
                        "team_size": r.get("team_size"),
                        "created_at": r.get("created_at"),
                    }
                    for r in unassigned_inquiries_rows[:5]
                ],
            },
        },
        "series": series,
    }


@router.get("/admin/users/{uid}/detail")
async def user_detail(uid: UUID, u: CurrentUser) -> dict:
    """Metadata-only user detail view (masked email, no doc/chat text, no impersonation)."""
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        profile = await s.one(
            """SELECT a.id, a.name, a.email, a.plan, a.complimentary, a.verified,
                      a.created_at, a.last_active_at, a.suspended, a.period_end,
                      usr.role,
                      coalesce((SELECT count(*)::int FROM public.sessions sess
                                WHERE sess.user_id = a.id), 0) AS active_sessions_count,
                      coalesce((SELECT count(*)::int FROM public.workspace_members wm
                                WHERE wm.user_id = a.id), 0) AS workspaces_count
               FROM public.dm_business_accounts() a
               JOIN public.users usr ON usr.id = a.id
               WHERE a.id = :uid""",
            uid=uid,
        )
        if not profile:
            raise HTTPException(404, "User not found.")

        usage = await s.one(
            "SELECT documents, questions, storage_bytes FROM public.dm_business_usage(:uid)",
            uid=uid,
        ) or {}

        grants = await s.rows(
            "SELECT plan, complimentary, status, started, expires "
            "FROM public.dm_subscription_history(:uid, 0)",
            uid=uid,
        )

        tickets = await s.rows(
            """SELECT id, subject, status, priority, created_at
               FROM public.support_tickets
               WHERE user_id = :uid
               ORDER BY created_at DESC LIMIT 20""",
            uid=uid,
        )

        inquiries = await s.rows(
            """SELECT id, organization, team_size, handled,
                      coalesce(status, CASE WHEN handled THEN 'Resolved' ELSE 'New' END) AS status,
                      created_at
               FROM public.team_inquiries
               WHERE user_id = :uid
               ORDER BY created_at DESC LIMIT 20""",
            uid=uid,
        )

        audit_rows = await s.rows(
            """SELECT id, action, actor_role, result, reason, created_at
               FROM public.audit_logs
               WHERE target_id = :uid_str OR details->>'target_user_id' = :uid_str
               ORDER BY created_at DESC LIMIT 25""",
            uid_str=str(uid),
        )

        notes = await s.rows(
            """SELECT n.id, n.body, n.created_at, n.author_id, usr.name AS author_name
               FROM public.admin_user_notes n
               LEFT JOIN public.users usr ON usr.id = n.author_id
               WHERE n.user_id = :uid
               ORDER BY n.created_at DESC LIMIT 50""",
            uid=uid,
        )

    return {
        "profile": {
            "id": str(profile["id"]),
            "name": profile.get("name"),
            "email": mask_email_hint(profile.get("email")),
            "role": profile.get("role"),
            "plan": profile.get("plan"),
            "complimentary": bool(profile.get("complimentary")),
            "verified": bool(profile.get("verified")),
            "suspended": bool(profile.get("suspended")),
            "period_end": profile.get("period_end"),
            "created_at": profile.get("created_at"),
            "last_active_at": profile.get("last_active_at"),
            "active_sessions_count": int(profile.get("active_sessions_count") or 0),
            "workspaces_count": int(profile.get("workspaces_count") or 0),
        },
        "usage": {
            "pdfs": int(usage.get("documents") or 0),
            "questions": int(usage.get("questions") or 0),
            "storage_bytes": int(usage.get("storage_bytes") or 0),
        },
        "grants": grants,
        "tickets": [
            {
                "id": str(t["id"]),
                "subject": t.get("subject"),
                "status": t.get("status"),
                "priority": t.get("priority"),
                "created_at": t.get("created_at"),
            }
            for t in tickets
        ],
        "inquiries": [
            {
                "id": str(inq["id"]),
                "organization": inq.get("organization"),
                "team_size": inq.get("team_size"),
                "handled": bool(inq.get("handled")),
                "status": inq.get("status"),
                "created_at": inq.get("created_at"),
            }
            for inq in inquiries
        ],
        "audit": [
            {
                "id": a.get("id"),
                "action": a.get("action"),
                "actor_role": a.get("actor_role"),
                "result": a.get("result") or "completed",
                "reason": a.get("reason"),
                "created_at": a.get("created_at"),
            }
            for a in audit_rows
        ],
        "notes": [
            {
                "id": str(n["id"]),
                "body": n.get("body"),
                "author_id": str(n["author_id"]) if n.get("author_id") else None,
                "author_name": n.get("author_name"),
                "created_at": n.get("created_at"),
            }
            for n in notes
        ],
    }


@router.post("/admin/users/{uid}/notes")
async def create_user_note(
    uid: UUID, body: NoteCreateBody, request: Request, u: CurrentUser
) -> dict:
    """Add an internal admin-only note to a user account."""
    require_admin_role(u, "support")
    note_text = body.body.strip()
    if not note_text:
        raise HTTPException(422, "Note body cannot be empty.")
    async with db(u["id"]) as s:
        target = await s.one("SELECT id FROM public.users WHERE id = :uid", uid=uid)
        if not target:
            raise HTTPException(404, "User not found.")
        created = await s.one(
            """INSERT INTO public.admin_user_notes (user_id, author_id, body)
               VALUES (:uid, :author_id, :body)
               RETURNING id, user_id, author_id, body, created_at""",
            uid=uid,
            author_id=u["id"],
            body=note_text,
        )
        await write_admin_audit(
            s,
            u,
            request,
            "user.note.create",
            target_id=str(uid),
            after_state={"note_id": str(created["id"]) if created else None, "length": len(note_text)},
        )
    return {
        "ok": True,
        "note": {
            "id": str(created["id"]) if created else None,
            "user_id": str(uid),
            "author_id": str(u["id"]),
            "body": note_text,
            "created_at": created.get("created_at") if created else None,
        },
    }


@router.post("/admin/users/{uid}/reveal-email")
async def reveal_user_email(uid: UUID, request: Request, u: CurrentUser) -> dict:
    """Audited reveal of a user's unmasked email (admin+ and step-up required)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)
        target = await s.one(
            "SELECT id, email FROM public.users WHERE id = :uid", uid=uid
        )
        if not target:
            raise HTTPException(404, "User not found.")
        await write_admin_audit(
            s,
            u,
            request,
            "user.email.reveal",
            target_id=str(uid),
            after_state={"email_hint": mask_email_hint(target.get("email"))},
        )
    return {"id": str(uid), "email": target.get("email")}


@router.post("/admin/users/bulk/export")
async def bulk_export_users(
    body: BulkExportBody, u: CurrentUser
) -> dict:
    """Export selected user metadata as formula-safe CSV (zero doc/chat text)."""
    require_admin_role(u, "viewer")
    unique_ids = [str(uid) for uid in dict.fromkeys(body.user_ids)]
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, name, email, plan, suspended, verified, created_at, last_active_at
               FROM public.dm_business_accounts()
               WHERE id::text = ANY(:ids)
               ORDER BY created_at DESC, id DESC""",
            ids=unique_ids,
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["id", "name", "email", "plan", "suspended", "verified", "created_at", "last_active_at"]
    )
    for r in rows:
        email = mask_email_hint(r.get("email")) if body.mask_emails else (r.get("email") or "")
        writer.writerow(
            [
                safe_csv_value(r.get("id")),
                safe_csv_value(r.get("name")),
                safe_csv_value(email),
                safe_csv_value(r.get("plan")),
                safe_csv_value(r.get("suspended")),
                safe_csv_value(r.get("verified")),
                safe_csv_value(r.get("created_at")),
                safe_csv_value(r.get("last_active_at")),
            ]
        )
    return {"csv": buf.getvalue(), "count": len(rows)}


@router.post("/admin/users/bulk/temp-pro")
async def bulk_temp_pro(
    body: BulkTempProBody, request: Request, u: CurrentUser
) -> dict:
    """Grant temporary Pro access to selected non-admin users (admin+ and step-up required)."""
    require_admin_role(u, "admin")
    expiry = datetime.now(UTC) + timedelta(days=body.days)
    granted: list[str] = []
    skipped: list[str] = []

    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        for uid in dict.fromkeys(body.user_ids):
            if str(uid) == str(u["id"]):
                skipped.append(str(uid))
                continue
            target = await s.one(
                """SELECT usr.id, usr.role, a.plan
                   FROM public.users usr
                   LEFT JOIN public.dm_business_accounts() a ON a.id = usr.id
                   WHERE usr.id = :uid""",
                uid=uid,
            )
            if not target or target.get("role") == "admin":
                skipped.append(str(uid))
                continue
            current_plan = target.get("plan") or "Free"
            if current_plan == "Business":
                skipped.append(str(uid))
                continue
            result = await s.one(
                "SELECT public.dm_access(:target, :expected, 'Pro', :expiry) AS status",
                target=uid,
                expected=current_plan,
                expiry=expiry,
            )
            if result and result.get("status") == "ok":
                granted.append(str(uid))
            else:
                skipped.append(str(uid))

        await write_admin_audit(
            s,
            u,
            request,
            "user.bulk.temp_pro",
            after_state={
                "days": body.days,
                "granted_count": len(granted),
                "skipped_count": len(skipped),
            },
            reason=body.reason.strip(),
        )

    return {"ok": True, "granted": granted, "skipped": skipped}
