"""Billing and personal usage routes."""

import hashlib
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request

from ...core.config import settings as cfg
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
            "billing_enabled": cfg.billing_enabled,
            "subscription": await current(s, uid),
            "plans": await s.rows(
                "SELECT name,monthly_documents,max_pages,monthly_questions,max_mb,active FROM plans ORDER BY monthly_documents"
            ),
        }


@router.post("/billing/checkout")
async def checkout(u: CurrentUser) -> dict:
    if not (
        cfg.billing_enabled
        and cfg.razorpay_amount_minor > 0
        and cfg.razorpay_key_id
        and cfg.razorpay_plan_id
        and cfg.razorpay_key_secret.get_secret_value()
        and cfg.razorpay_webhook_secret.get_secret_value()
    ):
        raise HTTPException(503, "Paid upgrades are currently disabled.")
    uid = u["id"]
    reservation = "pending_" + uuid4().hex
    async with db() as s:
        await usage(s, uid)
        sub = await current(s, uid)
        if sub:
            if sub["status"] == "pending" and sub["checkout_url"]:
                return {"url": sub["checkout_url"]}
            raise HTTPException(
                409, "Subscription active or checkout already in progress."
            )
        if not await s.one(
            """INSERT INTO subscriptions(user_id,plan_id,provider,external_id,status)
        SELECT :uid,id,'razorpay',:eid,'pending' FROM plans WHERE name='Pro' AND active RETURNING id""",
            uid=uid,
            eid=reservation,
        ):
            raise HTTPException(409, "Plan unavailable.")
    result = await gateway.checkout(uid)
    async with db() as s:
        await s.rows(
            """UPDATE subscriptions SET external_id=:eid,checkout_url=:url
        WHERE user_id=:uid AND external_id=:reservation AND status='pending'""",
            uid=uid,
            reservation=reservation,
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
        if (
            not sub
            or sub["status"] == "canceling"
            or sub["external_id"].startswith("pending_")
        ):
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
    raw = await request.body()
    event = gateway.verify(raw, request.headers.get("x-razorpay-signature", ""))
    digest = hashlib.sha256(raw).hexdigest()
    await process(event, request.headers.get("x-razorpay-event-id") or digest, digest)
    return {"ok": True}
