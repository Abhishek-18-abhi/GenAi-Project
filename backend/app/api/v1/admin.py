"""Administrator-only operational metrics and monthly costs."""

from fastapi import APIRouter, HTTPException, Query

from ...core.database import db
from ...core.health import check_runtime_role, production, role_ready
from ...core.security import CurrentUser

router = APIRouter()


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
