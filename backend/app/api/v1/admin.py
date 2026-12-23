"""Administrator-only operational metrics and monthly costs."""

from fastapi import APIRouter, HTTPException, Query

from ...core.database import db
from ...core.health import check_runtime_role
from ...core.security import CurrentUser

router = APIRouter()


@router.get("/admin/health")
async def health(u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    role = await check_runtime_role()
    return {"status": "ok", "runtime_role": role}


@router.get("/admin")
async def stats(u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db() as s:
        row = await s.one("""SELECT (SELECT count(*) FROM users) users,coalesce(sum(tokens_used),0) tokens,
        coalesce(sum(pages_processed),0) pages,coalesce(sum(questions_asked),0) questions FROM usage_records""")
        row.update(await s.one("select * from dm_metrics(:uid)", uid=u["id"]))
        cost = await s.one("""SELECT coalesce(sum(micros),0) AS micros FROM ai_charges
            WHERE created_at>=date_trunc('month',now(),'UTC')""")
        row["estimated_usd"] = (
            float(
                (
                    await s.one(
                        "SELECT coalesce(sum(micros),0) AS micros FROM ai_charges"
                    )
                )["micros"]
            )
            / 1_000_000
        )
        row["monthly_estimated_usd"] = float(cost["micros"]) / 1_000_000
        return row


@router.get("/admin/costs")
async def costs(u: CurrentUser, offset: int = Query(default=0, ge=0)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db() as s:
        rows = await s.rows(
            """SELECT u.id,u.email,coalesce(sum(a.tokens),0)::bigint AS tokens,
        coalesce(sum(a.micros),0)/1000000.0 AS estimated_usd,
        count(a.id) AS requests,count(*) FILTER(WHERE a.state IN ('reserved','uncertain')) AS unsettled
        FROM users u LEFT JOIN ai_charges a ON a.user_id=u.id
        AND a.created_at>=date_trunc('month',now(),'UTC')
        GROUP BY u.id,u.email ORDER BY estimated_usd DESC,tokens DESC,u.id
        LIMIT 51 OFFSET :offset""",
            offset=offset,
        )
    return {"items": rows[:50], "more": len(rows) > 50}
