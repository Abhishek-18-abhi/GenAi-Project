"""Provider boundary for recurring checkout and verified webhook events."""

import hashlib
import hmac
import json
from typing import Protocol
from uuid import UUID

import httpx
from fastapi import HTTPException

from ..core.config import settings as cfg
from ..core.database import db


async def release_unlinked(s, uid, reservation=None):
    """Only retire internal placeholders. Never expire a real provider subscription here."""
    await s.rows(
        """UPDATE subscriptions SET status='ended'
        WHERE user_id=:uid AND status='pending' AND provider='razorpay'
        AND external_id ~ '^pending_[0-9a-f]{32}$' AND checkout_url IS NULL
        AND ((CAST(:reservation AS text) IS NULL AND created_at<now()-interval '2 minutes')
        OR external_id=:reservation)""",
        uid=uid,
        reservation=reservation,
    )


class Billing(Protocol):
    async def checkout(self, uid: UUID) -> dict: ...
    async def cancel(self, external: str, end: bool) -> dict: ...
    def verify(self, raw: bytes, signature: str) -> dict: ...


class Razorpay:
    async def post(self, path: str, body: dict) -> dict:
        secret = cfg.razorpay_key_secret.get_secret_value()
        if not (
            secret
            and cfg.razorpay_plan_id
            and cfg.razorpay_webhook_secret.get_secret_value()
        ):
            raise HTTPException(503, "Razorpay is not configured.")
        async with httpx.AsyncClient(
            auth=(cfg.razorpay_key_id, secret), timeout=15
        ) as client:
            try:
                result = await client.post(
                    "https://api.razorpay.com/v1/subscriptions" + path, json=body
                )
                result.raise_for_status()
                return result.json()
            except httpx.HTTPError:
                raise HTTPException(
                    502, "Razorpay could not process this request."
                ) from None

    async def checkout(self, uid: UUID) -> dict:
        return await self.post(
            "",
            {
                "plan_id": cfg.razorpay_plan_id,
                "total_count": 120,
                "quantity": 1,
                "customer_notify": 1,
                "notes": {"account": str(uid)},
            },
        )

    async def cancel(self, external: str, end: bool) -> dict:
        return await self.post(f"/{external}/cancel", {"cancel_at_cycle_end": int(end)})

    def verify(self, raw: bytes, signature: str) -> dict:
        key = cfg.razorpay_webhook_secret.get_secret_value()
        if not key or not hmac.compare_digest(
            hmac.new(key.encode(), raw, hashlib.sha256).hexdigest(), signature
        ):
            raise HTTPException(401, "Invalid signature.")
        try:
            event = json.loads(raw)
            if not isinstance(event, dict):
                raise ValueError
            return event
        except ValueError:
            raise HTTPException(400, "Malformed event.") from None


gateway: Billing = Razorpay()


def valid_payment(payment: dict, sub: dict) -> bool:
    return bool(
        cfg.razorpay_amount_minor > 0
        and payment.get("amount") == cfg.razorpay_amount_minor
        and payment.get("currency") == cfg.razorpay_currency
        and payment.get("status") == "captured"
        and payment.get("id")
        and sub.get("current_start")
        and sub.get("current_end")
        and sub["current_end"] > sub["current_start"]
        and sub.get("quantity", 1) == 1
    )


async def process(event: dict, event_id: str, digest: str) -> None:
    """Only a signed, matching charge can extend paid access."""
    payload = event.get("payload", {})
    sub = payload.get("subscription", {}).get("entity", {})
    if not sub or sub.get("plan_id") != cfg.razorpay_plan_id:
        return
    # The verified provider payload is the only tenant context for a callback.
    notes = sub.get("notes")
    account = notes.get("account") if isinstance(notes, dict) else None
    try:
        if not isinstance(account, str):
            raise ValueError
        uid = UUID(account)
        if account != str(uid):
            raise ValueError
    except ValueError:
        raise HTTPException(403, "Subscription account does not match.") from None
    kind = event["event"]
    async with db(uid) as s:
        row = await s.one(
            "SELECT * FROM subscriptions WHERE provider='razorpay' AND external_id=:eid FOR UPDATE",
            eid=sub["id"],
        )
        if not row:
            raise HTTPException(503, "Subscription pending reconciliation.")
        if account != str(row["user_id"]):
            raise HTTPException(403, "Subscription account does not match.")
        inserted = await s.one(
            """INSERT INTO payment_events(event_id,kind,digest,external_id,state)
        VALUES(:id,:kind,:digest,:eid,'received') ON CONFLICT DO NOTHING RETURNING event_id""",
            id=event_id,
            kind=kind,
            digest=digest,
            eid=sub["id"],
        )
        if not inserted:
            found = await s.one(
                "SELECT digest FROM payment_events WHERE event_id=:id", id=event_id
            )
            if found["digest"] != digest:
                raise HTTPException(409, "Conflicting event.")
            return
        params = {"uid": row["user_id"], "sid": row["id"], "stamp": event["created_at"]}
        if kind == "subscription.charged":
            payment = payload["payment"]["entity"]
            if not valid_payment(payment, sub):
                await s.rows(
                    "UPDATE payment_events SET state='rejected' WHERE event_id=:id",
                    id=event_id,
                )
                return
            inserted = await s.one(
                """INSERT INTO payments(user_id,subscription_id,amount_minor,currency,provider,external_id,status)
                VALUES(:uid,:sid,:amount,:currency,'razorpay',:pid,'captured')
                ON CONFLICT DO NOTHING RETURNING id""",
                **params,
                amount=payment["amount"],
                currency=payment["currency"],
                pid=payment["id"],
            )
            if inserted:
                await s.rows(
                    """UPDATE subscriptions SET period_start=to_timestamp(:start),period_end=to_timestamp(:end),
                    status=CASE WHEN status='canceling' THEN status ELSE 'active' END,event_time=:stamp
                    WHERE id=:sid AND user_id=:uid AND event_time<=:stamp AND status IN ('pending','active','canceling')""",
                    **params,
                    start=sub["current_start"],
                    end=sub["current_end"],
                )
        elif kind in (
            "subscription.cancelled",
            "subscription.completed",
            "subscription.expired",
        ):
            await s.rows(
                """UPDATE subscriptions SET status='ended',event_time=:stamp WHERE id=:sid AND user_id=:uid
                AND event_time<=:stamp""",
                **params,
            )
        await s.rows(
            "UPDATE payment_events SET state='processed' WHERE event_id=:id",
            id=event_id,
        )
