"""Platform-only access grants and non-enforcing plan proposals."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...core.admin_auth import require_admin_role
from ...core.database import db
from ...core.security import CurrentUser
from .collaboration import SUBSCRIPTION_MATRIX_PROPOSAL

router = APIRouter()
Plan = Literal["Free", "Pro", "Business"]
Feature = Literal[
    "multi_format_import", "priority_indexing", "branding", "audit_exports"
]


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    price: int = Field(ge=0, le=1000000)
    documents: int = Field(ge=1, le=1000)
    pages: int | None = Field(ge=1, le=300)
    trial_days: int = Field(ge=1, le=365)
    features: list[Feature] = Field(max_length=4)


class Access(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected: Plan
    plan: Plan
    days: int | None = Field(default=None, ge=1, le=365)
    expires: date | None = Field(default=None, strict=False)
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")

    @model_validator(mode="after")
    def valid(self):
        if self.days and self.expires:
            raise ValueError("Choose either days or expiry.")
        if self.plan == "Free" and (
            self.days or self.expires or self.expected == "Free"
        ):
            raise ValueError("Only premium access can expire or be revoked.")
        if (
            self.expires
            and not 0 <= (self.expires - datetime.now(UTC).date()).days < 365
        ):
            raise ValueError("Choose an expiry within the next 365 days.")
        return self


def authorize(u, min_role: str = "viewer"):
    require_admin_role(u, min_role)


async def record(s, u, request, action, details):
    await s.rows(
        """INSERT INTO public.audit_logs(user_id,action,request_id,details)
        VALUES (:uid,:action,:rid,CAST(:details AS jsonb))""",
        uid=u["id"],
        action=action,
        rid=getattr(request.state, "request_id", None),
        details=json.dumps(details, default=str),
    )


@router.get("/admin/plans")
async def plans(u: CurrentUser):
    authorize(u, "viewer")
    async with db(u["id"]) as s:
        rows = await s.rows("SELECT plan,proposal FROM public.plan_drafts")
    drafts = {r["plan"]: r["proposal"] for r in rows}
    items = []
    for tier in SUBSCRIPTION_MATRIX_PROPOSAL["tiers"]:
        name = tier["label"]
        limits = tier["proposed_limits"]
        default = {
            "price": tier["price_inr_monthly"],
            "documents": limits["documents"],
            "pages": limits["pages_per_pdf"],
            "trial_days": 7,
            "features": [k for k, v in limits.items() if v is True],
        }
        items.append(dict(plan=name, **drafts.get(name, default)))
    return {"items": items, "enforced": False}


@router.patch("/admin/plans/{plan}")
async def save_plan(plan: Plan, body: Draft, request: Request, u: CurrentUser):
    authorize(u, "owner")
    if (
        (plan == "Free") != (body.price == 0)
        or (plan == "Business") != (body.pages is None)
        or len(set(body.features)) != len(body.features)
    ):
        raise HTTPException(
            422,
            "Keep Free at ₹0, premium prices positive and the Business page policy unchanged. Select each feature once.",
        )
    async with db(u["id"]) as s:
        await s.rows(
            """INSERT INTO public.plan_drafts(plan,proposal) VALUES (:plan,CAST(:proposal AS jsonb))
            ON CONFLICT (plan) DO UPDATE SET proposal=excluded.proposal,updated_at=now()""",
            plan=plan,
            proposal=body.model_dump_json(),
        )
        await record(s, u, request, "plans.draft", dict(plan=plan, **body.model_dump()))
    return {"ok": True, "enforced": False}


@router.get("/admin/subscriptions")
async def subscriptions(
    u: CurrentUser,
    target: UUID | None = None,
    offset: int = Query(default=0, ge=0, le=2147483647),
):
    authorize(u, "viewer")
    async with db(u["id"]) as s:
        rows = await s.rows(
            "SELECT * FROM public.dm_subscription_history(:target,:offset)",
            target=target,
            offset=offset,
        )
    return {"items": rows[:20], "more": len(rows) > 20}


@router.patch("/admin/users/{id}/access")
async def access(id: UUID, body: Access, request: Request, u: CurrentUser):
    authorize(u, "admin")
    if id == u["id"]:
        raise HTTPException(403, "You cannot change your own access.")
    expiry = None
    if body.days:
        expiry = datetime.now(UTC) + timedelta(days=body.days)
    elif body.expires:
        expiry = datetime.combine(
            body.expires + timedelta(days=1), datetime.min.time(), UTC
        )
    async with db(u["id"]) as s:
        result = await s.one(
            "SELECT public.dm_access(:target,:expected,:plan,:expiry) AS status",
            target=id,
            expected=body.expected,
            plan=body.plan,
            expiry=expiry,
        )
        if result["status"] == "forbidden":
            raise HTTPException(403, "Administrator accounts are protected.")
        if result["status"] == "missing":
            raise HTTPException(404, "User not found.")
        if result["status"] != "ok":
            raise HTTPException(
                409,
                "Access changed or a subscription is in progress. Refresh the directory.",
            )
        target = await s.one("SELECT email FROM public.users WHERE id=:id", id=id)
        action = (
            "access.revoke"
            if body.plan == "Free"
            else "access.grant"
            if body.expected == "Free"
            else "access.change"
        )
        await record(
            s,
            u,
            request,
            action,
            {
                "target_user_id": id,
                "target_email": target["email"],
                "previous": body.expected,
                "plan": body.plan,
                "expires": expiry,
                "reason": body.reason,
            },
        )
    return {"ok": True, "expires": expiry}
