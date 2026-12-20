"""Aggregate-only operational metrics."""

from fastapi import APIRouter, HTTPException

from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser

router = APIRouter()


@router.get("/admin")
async def stats(u: CurrentUser) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    async with db() as s:
        row = await s.one("""SELECT (SELECT count(*) FROM users) users,coalesce(sum(tokens_used),0) tokens,
        coalesce(sum(pages_processed),0) pages,coalesce(sum(questions_asked),0) questions FROM usage_records""")
        row.update(await s.one("select * from dm_metrics(:uid)", uid=u["id"]))
        row["estimated_usd"] = (
            float(row["tokens"]) * settings.usd_per_million_tokens / 1_000_000
        )
        return row
