"""Billing and personal usage routes."""

import hashlib
import logging
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request

from ...core.config import settings as cfg
from ...core.database import Repository, db
from ...core.security import CurrentUser
from ...services.billing_service import (
    checkout_url,
    gateway,
    process,
    release_unlinked,
    test_link,
    test_ready,
)
from ...services.limits import limit
from ...services.usage_service import usage

router = APIRouter()


async def current(s: Repository, uid: UUID) -> dict:
    await release_unlinked(s, uid)
    sub = await s.one(
        """SELECT status,external_id,checkout_url,period_end FROM subscriptions
        WHERE user_id=:uid AND status IN ('active','pending','canceling')""",
        uid=uid,
    )

    if (
        sub
        and sub.get("checkout_url")
        and (
            not cfg.billing_enabled
            or not test_ready()
            or not checkout_url(sub["checkout_url"])
        )
    ):
        sub = {**sub, "checkout_url": None}
    return sub


@router.post("/billing/test-checkout")
async def create_demo(u: CurrentUser) -> dict:
    await limit("checkout", str(u["id"]), 4)
    return await test_link(UUID(str(u["id"])))


@router.get("/billing/test-checkout/{link}")
async def demo_status(link: str, u: CurrentUser) -> dict:
    await limit("checkout-status", str(u["id"]), 15)
    return await test_link(UUID(str(u["id"])), link)


@router.get("/usage")
async def account(u: CurrentUser) -> dict:
    async with db() as s:
        uid = u["id"]
        return {
            "usage": await usage(s, uid),
            "billing_enabled": cfg.billing_enabled and test_ready(),
            "test_checkout": test_ready(),
            "activity": await s.one(
                """SELECT
                ((SELECT coalesce(sum(size_bytes),0) FROM documents WHERE user_id=:uid)
                +(SELECT coalesce(sum(size_bytes),0) FROM upload_intents WHERE user_id=:uid AND expires_at>now()))::bigint AS storage_bytes,
                (SELECT count(*) FROM developer_keys WHERE owner_id=:uid AND expires_at>now()) AS active_keys,
                (SELECT count(*) FROM workspaces WHERE owner_id=:uid) AS owned_spaces,
                count(*) FILTER(WHERE operation LIKE 'summary%' AND created_at>=date_trunc('day',now(),'UTC')) AS summaries_today,
                coalesce(sum(tokens),0)::bigint AS budget_tokens,coalesce(sum(micros),0)::bigint AS budget_micros
                FROM ai_charges WHERE user_id=:uid AND created_at>=date_trunc('month',now(),'UTC')""",
                uid=uid,
            ),
            "history": await s.rows(
                """SELECT period_start,documents_processed,pages_processed,questions_asked,tokens_used
                FROM usage_records WHERE user_id=:uid ORDER BY period_start DESC LIMIT 6""",
                uid=uid,
            ),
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
        and test_ready()
        and cfg.razorpay_plan_id
        and cfg.razorpay_key_secret.get_secret_value()
        and cfg.razorpay_webhook_secret.get_secret_value()
    ):
        raise HTTPException(503, "Paid upgrades are currently disabled.")
    uid = u["id"]
    await limit("checkout", str(uid), 4)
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
    try:
        result = await gateway.checkout(uid)
        eid, url = result["id"], result["short_url"]
        if not re.fullmatch(r"sub_[A-Za-z0-9]+", eid) or not checkout_url(url):
            raise ValueError
    except Exception as exc:
        # No link has been disclosed. A crash before cleanup is handled by the TTL.
        async with db() as s:
            await release_unlinked(s, uid, reservation)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(502, "Checkout unavailable. Please try again.") from None
    try:
        async with db() as s:
            linked = await s.one(
                """UPDATE subscriptions SET external_id=:eid,checkout_url=:url
                WHERE user_id=:uid AND external_id=:reservation AND status='pending'
                RETURNING id""",
                uid=uid,
                reservation=reservation,
                eid=eid,
                url=url,
            )
    except Exception:
        # A commit failure can have an unknown outcome. Leave the reservation
        # in place until the next read checks whether the link was persisted.
        logging.getLogger(__name__).warning("Checkout persistence needs reconciliation")
        raise HTTPException(
            503, "Reopen Plan in two minutes to check checkout status."
        ) from None
    if not linked:
        await gateway.cancel(eid, False)
        raise HTTPException(409, "Checkout expired. Please try again.")
    return {"url": url}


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


def receipt(row: dict) -> dict:
    currency = row["currency"]
    places = (
        0
        if currency
        in {
            "JPY",
            "KRW",
            "VND",
            "CLP",
            "XOF",
            "XAF",
            "UGX",
            "RWF",
            "BIF",
            "DJF",
            "GNF",
            "KMF",
            "PYG",
            "VUV",
            "XPF",
        }
        else 3
        if currency in {"KWD", "BHD", "OMR", "JOD", "TND", "IQD", "LYD"}
        else 2
    )
    whole, part = divmod(row["amount_minor"], 10**places)
    amount = f"{currency} {whole}" + (f".{part:0{places}d}" if places else "")
    date = row["created_at"].isoformat()
    reference = str(row["id"])
    text = "\n".join(
        [
            "DocuMind AI",
            "Payment receipt",
            f"Receipt {reference}",
            f"Recorded {date}",
            "Pro subscription",
            f"Amount received {amount}",
            f"Razorpay payment {row['external_id']}",
            "Status captured",
            "This payment acknowledgement is not a tax invoice.",
        ]
    )
    return {"id": reference, "amount": amount, "date": date, "text": text}


@router.get("/billing/receipts")
async def receipts(u: CurrentUser, offset: int = 0) -> dict:
    if offset < 0:
        raise HTTPException(422, "Invalid page.")
    async with db() as s:
        rows = await s.rows(
            """SELECT id,amount_minor,currency,created_at,external_id FROM payments
           WHERE user_id=:uid AND status='captured' AND provider='razorpay'
           ORDER BY created_at DESC,id LIMIT 21 OFFSET :offset""",
            uid=u["id"],
            offset=offset,
        )
    return {"items": [receipt(r) for r in rows[:20]], "more": len(rows) > 20}
