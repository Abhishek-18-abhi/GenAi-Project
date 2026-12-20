"""Billing and personal usage routes."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

from ...core.database import Repository, db
from ...core.security import CurrentUser
from ...services.billing_service import gateway, process
from ...services.usage_service import usage

router = APIRouter()


async def current(s: Repository, uid: UUID) -> dict:
    return await s.one(
        """SELECT status,external_id,checkout_url,period_end FROM subscriptions
        WHERE user_id=:uid AND status IN ('active','pending','canceling')""",
        uid=uid,
    )


@router.get("/usage")
async def account(u: CurrentUser) -> dict:
    async with db() as s:
        uid = u["id"]
        return {
            "usage": await usage(s, uid),
            "subscription": await current(s, uid),
            "plans": await s.rows(
                "SELECT name,monthly_documents,max_pages,monthly_questions,max_mb,active FROM plans ORDER BY monthly_documents"
            ),
        }


@router.post("/billing/checkout")
async def checkout(u: CurrentUser) -> dict:
    uid = u["id"]
    async with db() as s:
        await usage(s, uid)
        sub = await current(s, uid)
        if sub:
            if sub["status"] == "pending":
                return {"url": sub["checkout_url"]}
            raise HTTPException(409, "Already subscribed.")
        result = await gateway.checkout(uid)
        await s.rows(
            """INSERT INTO subscriptions(user_id,plan_id,provider,external_id,status,checkout_url)
            SELECT :uid,id,'razorpay',:eid,'pending',:url FROM plans WHERE name='Pro' AND active""",
            uid=uid,
            eid=result["id"],
            url=result["short_url"],
        )
        return {"url": result["short_url"]}


@router.post("/billing/cancel")
async def cancel(u: CurrentUser) -> dict:
    uid = u["id"]
    async with db() as s:
        await usage(s, uid)
        sub = await current(s, uid)
        if not sub or sub["status"] == "canceling":
            raise HTTPException(409, "No cancellable subscription.")
        end = sub["status"] == "active"
        await gateway.cancel(sub["external_id"], end)
        await s.rows(
            "UPDATE subscriptions SET status=:status WHERE user_id=:uid AND external_id=:eid",
            uid=uid,
            eid=sub["external_id"],
            status="canceling" if end else "ended",
        )
        return {"ok": True}


@router.post("/billing/webhook")
async def webhook(request: Request) -> dict:
    await process(
        gateway.verify(
            await request.body(), request.headers.get("x-razorpay-signature", "")
        )
    )
    return {"ok": True}
