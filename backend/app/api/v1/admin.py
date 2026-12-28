"""Team contact submissions, administrator inbox, accounts and metrics."""

import json
from datetime import date, datetime, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from ...core.admin_auth import mask_email_hint, require_admin_role
from ...core.config import settings
from ...core.database import db
from ...core.health import check_runtime_role, production, role_ready
from ...core.security import CurrentUser
from ...services.limits import limit
from . import plans

router = APIRouter()
router.include_router(plans.router)


class ProAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


@router.get("/admin/overview")
async def overview(
    u: CurrentUser,
    days: int = Query(default=30, ge=1, le=366),
    start: date | None = None,
    end: date | None = None,
) -> dict:
    """Account totals are current. Growth and recorded activity use inclusive UTC dates."""
    require_admin_role(u, "viewer")
    if (start is None) != (end is None):
        raise HTTPException(422, "Choose both start and end dates.")
    end = end or datetime.now(timezone.utc).date()
    start = start or end - timedelta(days=days - 1)
    if not 0 <= (end - start).days < 366:
        raise HTTPException(422, "Choose a range from 1 to 366 days.")
    async with db(u["id"]) as s:
        row = await s.one(
            """WITH accounts AS MATERIALIZED (
                SELECT id,name,plan,suspended,created_at,
                    (created_at AT TIME ZONE 'UTC')::date registered,
                    (last_active_at AT TIME ZONE 'UTC')::date last_seen
                FROM public.dm_business_accounts()
            ), daily AS (
                SELECT registered AS date,count(*) AS count
                FROM accounts WHERE registered BETWEEN :start AND :end
                GROUP BY registered ORDER BY registered
            ), recent AS (
                SELECT name,created_at FROM accounts WHERE registered BETWEEN :start AND :end
                ORDER BY created_at DESC,id DESC LIMIT 5
            )
            SELECT count(*) AS users,
                count(*) FILTER (WHERE NOT suspended AND last_seen BETWEEN :start AND :end) AS active,
                count(*) FILTER (WHERE plan='Free') AS free,
                count(*) FILTER (WHERE plan='Pro') AS pro,
                count(*) FILTER (WHERE plan='Business') AS business,
                count(*) FILTER (WHERE registered BETWEEN :start AND :end) AS new_users,
                (SELECT count(*) FROM public.team_inquiries WHERE NOT handled) AS open_inquiries,
                (SELECT count(*) FROM public.support_tickets WHERE status IN ('open','in_progress','awaiting_user')) AS open_tickets,
                (SELECT jsonb_agg(daily ORDER BY date) FROM daily) AS growth,
                (SELECT jsonb_agg(recent ORDER BY created_at DESC) FROM recent) AS recent
            FROM accounts""",
            start=start,
            end=end,
        )
    if not row["users"]:
        raise HTTPException(403, "Administrator access required.")
    counts = {item["date"]: item["count"] for item in row["growth"] or []}
    row["growth"] = [
        {"date": dt, "count": counts.get(dt.isoformat(), 0)}
        for dt in (start + timedelta(days=i) for i in range((end - start).days + 1))
    ]
    row["recent"] = row["recent"] or []
    return row


@router.get("/admin/users")
async def users(
    u: CurrentUser,
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    q: str = Query(default="", max_length=320, pattern=r"^[^\x00]*$"),
    details: bool = False,
    plan: Literal["Free", "Pro", "Business"] | None = None,
    status: Literal["active", "suspended"] | None = None,
    verified: bool | None = None,
    sort: Literal["newest", "oldest", "name", "last_active","email","status","plan"] = "newest",
    registered_from: date | None = None,
    registered_to: date | None = None,
) -> dict:
    require_admin_role(u, "viewer")
    if registered_from and registered_to and registered_from > registered_to:
        raise HTTPException(422, "Registration dates are reversed.")
    conditions = [
        "(strpos(lower(email),lower(:q))>0 OR strpos(lower(name),lower(:q))>0)"
    ]
    params = {"q": q.strip(), "offset": offset}
    for key, expression, value in (
        ("plan", "plan=:plan", plan),
        (
            "suspended",
            "suspended=:suspended",
            None if status is None else status == "suspended",
        ),
        ("verified", "verified=:verified", verified),
        ("start", "(created_at AT TIME ZONE 'UTC')::date>=:start", registered_from),
        ("end", "(created_at AT TIME ZONE 'UTC')::date<=:end", registered_to),
    ):
        if value is not None:
            conditions.append(expression)
            params[key] = value
    order = {
        "newest": "created_at DESC,id DESC",
        "oldest": "created_at,id",
        "name": "lower(name),id",
        "last_active": "last_active_at DESC NULLS LAST,id",
        "email":"lower(email),id", "status":"suspended,id","plan":"plan,id",
    }[sort]
    async with db(u["id"]) as s:
        if not details and len(conditions) == 1 and sort == "newest":
            rows = await s.rows(
                "SELECT * FROM public.dm_admin_users(:offset, :q)", **params
            )
        else:
            # Filter before pagination, then compute monthly usage only for this page.
            rows = await s.rows(
                f"""SELECT a.*, usage.*,
                           (SELECT role FROM public.users WHERE id=a.id) AS role
                    FROM (SELECT * FROM public.dm_business_accounts()
                          WHERE {" AND ".join(conditions)}
                          ORDER BY {order} LIMIT 21 OFFSET :offset) a
                    CROSS JOIN LATERAL public.dm_business_usage(a.id) usage
                    ORDER BY {order}""",
                **params,
            )
    for row in rows:
        row["email"] = mask_email_hint(row.get("email"))
    return {"items": rows[:20], "more": len(rows) > 20}


@router.patch("/admin/users/{id}/pro")
async def set_pro(id: UUID, body: ProAccess, request: Request, u: CurrentUser) -> dict:
    require_admin_role(u, "admin")
    reason = (body.reason or "").strip() or None
    async with db(u["id"]) as s:
        target = await s.one(
            "SELECT email,role FROM public.users WHERE id=:target FOR UPDATE", target=id
        )
        if id==u["id"] or target.get("role")=="admin":
            raise HTTPException(403,"Administrator accounts are protected.")
        if target and await s.one("""SELECT id FROM public.dm_business_accounts()
                            WHERE id=:target AND plan='Business'""",target=id):
            raise HTTPException(409,"Use Business access controls.")
        await s.rows("SELECT public.dm_expire_pro(:target)", target=id)
        result = await s.one(
            "SELECT public.dm_admin_pro(:target, :enabled) AS status",
            target=id,
            enabled=body.enabled,
        )
        if result["status"] == "forbidden":
            raise HTTPException(403, "Administrator access required.")
        if result["status"] == "missing":
            raise HTTPException(404, "User not found.")
        if result["status"] != "ok":
            raise HTTPException(409, "Subscription or checkout already in progress.")
        details = {
            "target_user_id": str(id),
            "target_email": target["email"] if target else None,
            "enabled": body.enabled,
            "reason": reason,
        }
        await s.execute(
            text("""INSERT INTO public.audit_logs(user_id, action, request_id, details)
                    VALUES (:uid, :action, :request_id, CAST(:details AS jsonb))"""),
            dict(
                uid=u["id"],
                action="pro.grant" if body.enabled else "pro.revoke",
                request_id=getattr(request.state, "request_id", None),
                details=json.dumps(details),
            ),
        )
    return {"ok": True}


class Inquiry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    organization: str | None = Field(
        default=None, max_length=120, pattern=r"^[^\x00]*$"
    )
    team_size: int = Field(ge=1, le=100_000)
    message: str = Field(min_length=10, max_length=2000, pattern=r"^[^\x00]*$")


class InquiryStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    handled: bool | None=None
    status: Literal["New","Under review","Awaiting response","Approved","Rejected","Resolved"]|None=None
    response:str|None=Field(default=None,max_length=1500,pattern=r"^[^\x00]*$")

    @model_validator(mode="after")
    def valid(self):
        if (self.status is None)==(self.handled is None):
            raise ValueError("Choose one inquiry status.")
        if self.status=="Awaiting response" and not (self.response or "").strip():
            raise ValueError("Include a question for the applicant.")
        return self


@router.post("/contact")
async def contact(body: Inquiry, u: CurrentUser) -> dict:
    await limit("contact", str(u["id"]), 3)
    async with db(u["id"]) as s:
        # Submitters have no SELECT policy, so avoid INSERT ... RETURNING.
        result = await s.execute(
            text("""INSERT INTO public.team_inquiries(user_id, organization, team_size, message)
                    SELECT id, :organization, :team_size, :message FROM public.users
                    WHERE id=:uid AND verified_at IS NOT NULL"""),
            dict(
                uid=u["id"],
                organization=body.organization or None,
                team_size=body.team_size,
                message=body.message,
            ),
        )
        if result.rowcount != 1:
            raise HTTPException(403, "Verify your email before contacting us.")
    return {"ok": True}


@router.get("/admin/inquiries")
async def inquiries(
    u: CurrentUser,
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    status: Literal["open","handled","all","New","Under review","Awaiting response","Approved","Rejected","Resolved"]="all",
    q:str=Query(default="",max_length=320,pattern=r"^[^\x00]*$"),
    details:bool=False,
) -> dict:
    require_admin_role(u, "support")
    state="coalesce(i.status,CASE WHEN i.handled THEN 'Resolved' ELSE 'New' END)"
    extra=f",i.user_id,a.name,{state} AS status,i.response" if details else ""
    async with db(u["id"]) as s:
        rows=await s.rows(
            f"""SELECT i.id,a.email,i.organization,i.team_size,i.message,i.created_at,i.handled{extra}
            FROM public.team_inquiries i JOIN public.users a ON a.id=i.user_id
            WHERE (:filter='all' OR (:filter='open' AND NOT i.handled)
                OR (:filter='handled' AND i.handled) OR {state}=:filter)
            AND strpos(lower(concat_ws(' ',i.id,a.name,a.email,i.organization,i.message)),lower(:q))>0
            ORDER BY i.handled,i.created_at DESC,i.id DESC LIMIT 21 OFFSET :offset""",
            filter=status,q=q.strip(),offset=offset)
        counts = await s.one(
            "SELECT count(*)::int AS open_count FROM public.team_inquiries WHERE NOT handled"
        )
    return {
        "items": rows[:20],
        "more": len(rows) > 20,
        "open_count": counts["open_count"] if counts else 0,
    }


@router.get("/admin/audit")
async def audit(
    u: CurrentUser, offset: int = Query(default=0, ge=0, le=2_147_483_647),
    q: str = Query(default="", max_length=200, pattern=r"^[^\x00]*$"),
    start: date | None = None, end: date | None = None,
) -> dict:
    require_admin_role(u, "viewer")
    if start and end and start > end:
        raise HTTPException(422, "The end date must follow the start date.")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT a.id, u.email AS actor_email, a.action, a.details, a.created_at,
                      coalesce(a.result,'Completed') AS result, a.target_id
               FROM public.audit_logs a LEFT JOIN public.users u ON u.id=a.user_id
               WHERE (CAST(:start AS date) IS NULL OR (a.created_at AT TIME ZONE 'UTC')::date>=:start)
                 AND (CAST(:end AS date) IS NULL OR (a.created_at AT TIME ZONE 'UTC')::date<=:end)
                 AND strpos(lower(concat_ws(' ',a.action,u.email,a.details->>'target_email',
                     a.details->>'target_user_id',a.details->>'ticket_id',a.details->>'announcement_id',
                     a.details->>'target_id',a.target_id,a.details->>'inquiry_id')),lower(:q))>0
               ORDER BY a.created_at DESC, a.id DESC LIMIT 21 OFFSET :offset""",
            offset=offset, q=q.strip(), start=start, end=end,
        )
    for row in rows:
        row["actor_email"] = mask_email_hint(row.get("actor_email"))
        details = row["details"] or {}
        if details.get("target_email"):
            details["target_email"] = mask_email_hint(details["target_email"])
        row["details"] = {k:details[k] for k in (
            "target_email","target_user_id","ticket_id","announcement_id","target_id",
            "reason","status","plan","days","keys","previous","expires","inquiry_id") if k in details}
        row["target"] = next((str(details[k]) for k in (
            "ticket_id","inquiry_id","announcement_id","target_id","target_user_id","plan") if details.get(k)), row.get("target_id") or "Platform")
    return {"items": rows[:20], "more": len(rows) > 20}


@router.patch("/admin/inquiries/{id}")
async def handle_inquiry(id: UUID, body: InquiryStatus, request:Request, u: CurrentUser) -> dict:
    require_admin_role(u, "support")
    status=body.status or ("Resolved" if body.handled else "New")
    response=(body.response or "").strip() or None
    async with db(u["id"]) as s:
        row=await s.one("""UPDATE public.team_inquiries i
            SET status=:status,response=:response,handled=:handled
            FROM public.users a WHERE i.id=:id AND a.id=i.user_id RETURNING i.user_id,a.email""",
            id=id,status=status,response=response,handled=status in ("Approved","Rejected","Resolved"))
        if not row:
            raise HTTPException(404,"Inquiry not found.")
        await plans.record(s,u,request,"inquiry.update",dict(target_email=row["email"],
            target_user_id=row["user_id"],inquiry_id=id,status=status,replied=bool(response)))
    return {"ok":True}


@router.get("/admin/health")
async def health(u: CurrentUser) -> dict:
    require_admin_role(u, "viewer")
    role = await check_runtime_role()
    if production() and not role_ready(role):
        raise HTTPException(503, "Database runtime role is not ready.")
    return {"status": "ok", "runtime_role": role}


@router.get("/admin")
async def stats(u: CurrentUser) -> dict:
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        row = await s.one("SELECT * FROM public.dm_admin_stats()")
        if not row:
            raise HTTPException(403, "Administrator access required.")
        counts = await s.one(
            "SELECT count(*)::int AS open_inquiries FROM public.team_inquiries WHERE NOT handled"
        )
    row["estimated_usd"] = float(row.pop("micros")) / 1_000_000
    row["monthly_estimated_usd"] = float(row.pop("monthly_micros")) / 1_000_000
    row["open_inquiries"] = counts["open_inquiries"] if counts else 0
    row["global_monthly_usd"] = settings.global_monthly_cents / 100
    row["global_monthly_tokens"] = settings.global_monthly_tokens
    return row


@router.get("/admin/costs")
async def costs(
    u: CurrentUser, offset: int = Query(default=0, ge=0, le=2_147_483_647)
) -> dict:
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        rows = await s.rows(
            "SELECT * FROM public.dm_admin_costs(:offset)", offset=offset
        )
    return {"items": rows[:50], "more": len(rows) > 50}
