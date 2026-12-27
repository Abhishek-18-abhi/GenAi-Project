"""Serialize per-account usage reservations in UTC calendar months."""

from uuid import UUID

from fastapi import HTTPException

from ..core.database import Repository


async def usage(s: Repository, uid: UUID) -> dict:
    """Lock user before resolving the plan and current meter."""
    await s.one("SELECT id FROM users WHERE id=:uid FOR UPDATE", uid=uid)
    await s.rows(
        """INSERT INTO usage_records(user_id,period_start,period_end)
        SELECT :uid,month,month+interval '1 month' FROM
        (SELECT date_trunc('month',now() at time zone 'UTC') AS month) m
        ON CONFLICT DO NOTHING""",
        uid=uid,
    )
    return await s.one(
        """SELECT r.*,CASE WHEN p.name='Team' THEN 'Business' ELSE p.name END AS name,
        least(p.max_mb,(SELECT CAST(value->>'value' AS integer) FROM platform_settings
                WHERE key='max_upload_mb_override')) AS max_mb,p.max_pages,CASE WHEN p.name='Team' THEN coalesce(p.monthly_documents,1000)
        ELSE p.monthly_documents END AS monthly_documents,p.monthly_questions,p.fair_use,
        p.monthly_tokens,p.monthly_cents,p.upload_slots,p.stored_mb,p.generation_slots,p.summaries_daily
        FROM usage_records r JOIN plans p ON p.id=coalesce(
        (SELECT plan_id FROM subscriptions WHERE user_id=:uid AND status IN ('active','canceling')
        AND period_end>now() AND period_start<=now() LIMIT 1),(SELECT id FROM plans WHERE name='Free'))
        WHERE r.user_id=:uid AND r.period_start=date_trunc('month',now() at time zone 'UTC')""",
        uid=uid,
    )


def check(plan: dict, pages: int = 0, size: int = 0) -> None:
    """Reject excessive uploads or questions."""
    if pages:
        if size > plan["max_mb"] * 1024**2 or (
            plan["max_pages"] is not None and pages > plan["max_pages"]
        ):
            raise HTTPException(402, "PDF exceeds the plan's size or page limit.")
        if plan["documents_processed"] >= plan["monthly_documents"]:
            raise HTTPException(402, "Monthly document allowance reached.")
    elif plan["questions_asked"] >= (plan["monthly_questions"] or plan["fair_use"]):
        raise HTTPException(
            402 if plan["monthly_questions"] else 429, "Monthly question limit reached."
        )


async def meter(
    s: Repository,
    uid: UUID,
    rid: UUID,
    docs: int = 0,
    pages: int = 0,
    questions: int = 0,
    tokens: int = 0,
) -> None:
    await s.rows(
        """UPDATE usage_records SET documents_processed=documents_processed+:docs,
    pages_processed=pages_processed+:pages,questions_asked=questions_asked+:questions,tokens_used=tokens_used+:tokens
    WHERE user_id=:uid AND id=:rid""",
        uid=uid,
        rid=rid,
        docs=docs,
        pages=pages,
        questions=questions,
        tokens=tokens,
    )
