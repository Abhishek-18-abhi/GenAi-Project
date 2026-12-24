"""Team contact submissions, administrator inbox, accounts and metrics."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from ...core.database import db
from ...core.health import check_runtime_role, production, role_ready
from ...core.security import CurrentUser
from ...services.limits import limit

router = APIRouter()


class ProAccess(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool


@router.get("/admin/users")
async def users(
    u: CurrentUser,
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
    q: str = Query(default="", max_length=320, pattern=r"^[^\x00]*$"),
) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db(u["id"]) as s:
        rows = await s.rows(
            "SELECT * FROM public.dm_admin_users(:offset, :q)",
            offset=offset,
            q=q.strip(),
        )
    return {"items": rows[:20], "more": len(rows) > 20}


@router.patch("/admin/users/{id}/pro")
async def set_pro(id: UUID, body: ProAccess, u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db(u["id"]) as s:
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

    handled: bool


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
    u: CurrentUser, offset: int = Query(default=0, ge=0, le=2_147_483_647)
) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT i.id, a.email, i.organization, i.team_size, i.message, i.created_at, i.handled
               FROM public.team_inquiries i JOIN public.users a ON a.id=i.user_id
               ORDER BY i.handled, i.created_at DESC, i.id DESC LIMIT 21 OFFSET :offset""",
            offset=offset,
        )
    return {"items": rows[:20], "more": len(rows) > 20}


@router.patch("/admin/inquiries/{id}")
async def handle_inquiry(id: UUID, body: InquiryStatus, u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db(u["id"]) as s:
        row = await s.one(
            "UPDATE public.team_inquiries SET handled=:handled WHERE id=:id RETURNING id",
            id=id,
            handled=body.handled,
        )
        if not row:
            raise HTTPException(404, "Inquiry not found.")
    return {"ok": True}


@router.get("/admin/health")
async def health(u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    role = await check_runtime_role()
    if production() and not role_ready(role):
        raise HTTPException(503, "Database runtime role is not ready.")
    return {"status": "ok", "runtime_role": role}


@router.get("/admin")
async def stats(u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db(u["id"]) as s:
        row = await s.one("SELECT * FROM public.dm_admin_stats()")
    if not row:
        raise HTTPException(403, "Administrator access required.")
    row["estimated_usd"] = float(row.pop("micros")) / 1_000_000
    row["monthly_estimated_usd"] = float(row.pop("monthly_micros")) / 1_000_000
    return row


@router.get("/admin/costs")
async def costs(
    u: CurrentUser, offset: int = Query(default=0, ge=0, le=2_147_483_647)
) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db(u["id"]) as s:
        rows = await s.rows(
            "SELECT * FROM public.dm_admin_costs(:offset)", offset=offset
        )
    return {"items": rows[:50], "more": len(rows) > 50}
