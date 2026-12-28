"""Phase 3 admin endpoints: versioned plan drafts, preview, publish, rollback, and subscriptions overview."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...core.admin_auth import (
    mask_email_hint,
    require_admin_role,
    require_step_up,
    write_admin_audit,
)
from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser
from ...services.plan_enforcement import (
    DEFAULT_PLANS,
    PLAN_ORDER,
    compute_impact_preview,
    invalidate_plan_cache,
    normalize_plan_config,
    validate_plan_draft,
)

router = APIRouter()
Plan = Literal["Free", "Pro", "Business"]


class DraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any]
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class PreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any] | None = None


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: str = Field(min_length=1, max_length=64)
    config: dict[str, Any] | None = None
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class RollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class ExtendSubscriptionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(ge=1, le=365)
    expected: Plan
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


class RevokeSubscriptionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected: Plan
    reason: str | None = Field(default=None, max_length=240, pattern=r"^[^\x00]*$")


async def _fetch_session_step_up(s: Any, u: dict) -> datetime | None:
    row = await s.one(
        "SELECT admin_step_up_at FROM public.sessions WHERE id = :sid AND user_id = :uid",
        sid=u.get("sid"),
        uid=u["id"],
    )
    return row.get("admin_step_up_at") if row else None


async def _load_latest_published(s: Any) -> dict[str, dict[str, Any]]:
    rows = await s.rows(
        """SELECT DISTINCT ON (plan) plan, version, config, published_by, reason, created_at
           FROM public.plan_versions
           ORDER BY plan, version DESC"""
    )
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        plan_name = row.get("plan")
        if plan_name in DEFAULT_PLANS:
            result[plan_name] = row
    return result


async def _load_drafts(s: Any) -> dict[str, dict[str, Any]]:
    rows = await s.rows("SELECT plan, proposal, updated_at FROM public.plan_drafts")
    return {r["plan"]: r for r in rows if r.get("plan") in DEFAULT_PLANS}


def _published_configs_map(latest_rows: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    configs: dict[str, dict[str, Any]] = {}
    for tier in PLAN_ORDER:
        row = latest_rows.get(tier)
        if row and isinstance(row.get("config"), dict):
            configs[tier] = normalize_plan_config(tier, row["config"])
        else:
            configs[tier] = normalize_plan_config(tier, DEFAULT_PLANS[tier])
    return configs


@router.get("/admin/plans/published")
async def get_published_plans(u: CurrentUser) -> dict:
    """Return published plan configs (enforced), current drafts, and version numbers."""
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        latest_rows = await _load_latest_published(s)
        draft_rows = await _load_drafts(s)

    items = []
    for tier in PLAN_ORDER:
        pub_row = latest_rows.get(tier)
        draft_row = draft_rows.get(tier)
        published_cfg = (
            normalize_plan_config(tier, pub_row["config"])
            if pub_row and isinstance(pub_row.get("config"), dict)
            else normalize_plan_config(tier, DEFAULT_PLANS[tier])
        )
        draft_cfg = (
            normalize_plan_config(tier, draft_row["proposal"])
            if draft_row and isinstance(draft_row.get("proposal"), dict)
            else None
        )
        items.append(
            {
                "plan": tier,
                "version": int(pub_row["version"]) if pub_row else 0,
                "config": published_cfg,
                "draft": draft_cfg,
                "draft_updated_at": draft_row.get("updated_at") if draft_row else None,
                "published_at": pub_row.get("created_at") if pub_row else None,
                "enforced": True,
            }
        )
    return {"items": items, "enforced": True}


@router.put("/admin/plans/{plan}/draft")
async def upsert_plan_draft(
    plan: Plan, body: DraftBody, request: Request, u: CurrentUser
) -> dict:
    """Validate and save a plan draft into public.plan_drafts (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        latest_rows = await _load_latest_published(s)
        all_configs = _published_configs_map(latest_rows)
        errors = validate_plan_draft(plan, body.config, all_configs=all_configs)
        if errors:
            raise HTTPException(422, {"errors": errors})

        normalized = normalize_plan_config(plan, body.config)
        await s.rows(
            """INSERT INTO public.plan_drafts(plan, proposal, updated_at)
               VALUES (:plan, CAST(:proposal AS jsonb), now())
               ON CONFLICT (plan)
               DO UPDATE SET proposal = excluded.proposal, updated_at = now()""",
            plan=plan,
            proposal=json.dumps(normalized),
        )
        await write_admin_audit(
            s,
            u,
            request,
            "plans.draft.update",
            target_id=plan,
            before_state=all_configs.get(plan),
            after_state=normalized,
            reason=body.reason,
        )
    return {"ok": True, "plan": plan, "draft": normalized, "enforced": True}


@router.post("/admin/plans/{plan}/preview")
async def preview_plan_impact(
    plan: Plan, body: PreviewBody, u: CurrentUser
) -> dict:
    """Compute impact preview for a proposed or drafted plan configuration (admin+)."""
    require_admin_role(u, "admin")
    async with db(u["id"]) as s:
        if body.config is not None:
            proposed = normalize_plan_config(plan, body.config)
        else:
            draft_row = await s.one(
                "SELECT proposal FROM public.plan_drafts WHERE plan = :plan",
                plan=plan,
            )
            if draft_row and isinstance(draft_row.get("proposal"), dict):
                proposed = normalize_plan_config(plan, draft_row["proposal"])
            else:
                latest_rows = await _load_latest_published(s)
                proposed = _published_configs_map(latest_rows)[plan]

        errors = validate_plan_draft(plan, proposed)
        if errors:
            raise HTTPException(422, {"errors": errors})

        usage_rows = await s.rows(
            """SELECT a.id AS user_id,
                      a.plan,
                      coalesce(count(d.id), 0)::int AS documents,
                      coalesce(max(d.page_count), 0)::int AS pages_per_pdf
               FROM public.dm_business_accounts() a
               LEFT JOIN public.documents d
                 ON d.user_id = a.id
                AND d.created_at >= date_trunc('month', now())
               WHERE a.plan = :plan
               GROUP BY a.id, a.plan""",
            plan=plan,
        )

    return compute_impact_preview(plan, proposed, usage_rows)


@router.post("/admin/plans/{plan}/publish")
async def publish_plan(
    plan: Plan, body: PublishBody, request: Request, u: CurrentUser
) -> dict:
    """Publish a plan draft as a new immutable version (owner + step-up + typed confirm)."""
    require_admin_role(u, "owner")
    expected_confirm = f"PUBLISH {plan.upper()}"
    if body.confirm != expected_confirm:
        raise HTTPException(400, f"Confirmation must exactly match '{expected_confirm}'.")

    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        latest_rows = await _load_latest_published(s)
        all_configs = _published_configs_map(latest_rows)

        if body.config is not None:
            raw_cfg = body.config
        else:
            draft_row = await s.one(
                "SELECT proposal FROM public.plan_drafts WHERE plan = :plan",
                plan=plan,
            )
            if not draft_row or not isinstance(draft_row.get("proposal"), dict):
                raise HTTPException(404, f"No draft found for plan '{plan}'.")
            raw_cfg = draft_row["proposal"]

        errors = validate_plan_draft(plan, raw_cfg, all_configs=all_configs)
        if errors:
            raise HTTPException(422, {"errors": errors})

        normalized = normalize_plan_config(plan, raw_cfg)
        current_ver = int(latest_rows[plan]["version"]) if plan in latest_rows else 0
        next_ver = current_ver + 1

        await s.rows(
            """INSERT INTO public.plan_versions(plan, version, config, published_by, reason)
               VALUES (:plan, :version, CAST(:config AS jsonb), :uid, :reason)""",
            plan=plan,
            version=next_ver,
            config=json.dumps(normalized),
            uid=u["id"],
            reason=body.reason,
        )
        await s.rows("DELETE FROM public.plan_drafts WHERE plan = :plan", plan=plan)

        await write_admin_audit(
            s,
            u,
            request,
            "plans.publish",
            target_id=f"{plan}:v{next_ver}",
            before_state=all_configs.get(plan),
            after_state={"version": next_ver, "config": normalized},
            reason=body.reason,
        )

    invalidate_plan_cache(plan)
    return {
        "ok": True,
        "plan": plan,
        "version": next_ver,
        "config": normalized,
        "enforced": True,
    }


@router.get("/admin/plans/{plan}/history")
async def plan_history(plan: Plan, u: CurrentUser) -> dict:
    """Return versioned publication history for a plan (viewer+)."""
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, plan, version, config, published_by, reason, created_at
               FROM public.plan_versions
               WHERE plan = :plan
               ORDER BY version DESC""",
            plan=plan,
        )
    items = [
        {
            "id": str(r["id"]),
            "plan": r["plan"],
            "version": int(r["version"]),
            "config": r.get("config"),
            "published_by": str(r["published_by"]) if r.get("published_by") else None,
            "reason": r.get("reason"),
            "created_at": r.get("created_at"),
        }
        for r in rows
    ]
    return {"plan": plan, "items": items}


@router.post("/admin/plans/{plan}/rollback/{version}")
async def rollback_plan(
    plan: Plan, version: int, body: RollbackBody, request: Request, u: CurrentUser
) -> dict:
    """Restore an older version of ``plan`` as a new published version (owner + step-up)."""
    require_admin_role(u, "owner")
    if version < 1:
        raise HTTPException(422, "Version must be >= 1.")

    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        target_row = await s.one(
            """SELECT version, config FROM public.plan_versions
               WHERE plan = :plan AND version = :version""",
            plan=plan,
            version=version,
        )
        if not target_row:
            raise HTTPException(404, f"Plan '{plan}' version {version} not found.")

        latest_rows = await _load_latest_published(s)
        all_configs = _published_configs_map(latest_rows)
        restored_cfg = normalize_plan_config(plan, target_row["config"])

        errors = validate_plan_draft(plan, restored_cfg, all_configs=all_configs)
        if errors:
            raise HTTPException(422, {"errors": errors})

        current_ver = int(latest_rows[plan]["version"]) if plan in latest_rows else 0
        new_ver = current_ver + 1
        reason = body.reason or f"Rollback to v{version}"

        await s.rows(
            """INSERT INTO public.plan_versions(plan, version, config, published_by, reason)
               VALUES (:plan, :version, CAST(:config AS jsonb), :uid, :reason)""",
            plan=plan,
            version=new_ver,
            config=json.dumps(restored_cfg),
            uid=u["id"],
            reason=reason,
        )

        await write_admin_audit(
            s,
            u,
            request,
            "plans.rollback",
            target_id=f"{plan}:v{new_ver}",
            before_state=all_configs.get(plan),
            after_state={
                "version": new_ver,
                "restored_from": version,
                "config": restored_cfg,
            },
            reason=reason,
        )

    invalidate_plan_cache(plan)
    return {
        "ok": True,
        "plan": plan,
        "version": new_ver,
        "restored_from": version,
        "config": restored_cfg,
        "enforced": True,
    }


@router.get("/admin/subscriptions/overview")
async def subscriptions_overview(u: CurrentUser) -> dict:
    """Return subscription counts, complimentary grants, expiring list, and history (viewer+)."""
    require_admin_role(u, "viewer")
    billing_enabled = bool(settings.billing_enabled)
    billing_status = "Billing enabled" if billing_enabled else "Billing not enabled"

    async with db(u["id"]) as s:
        counts_row = await s.one(
            """SELECT
                   count(*) FILTER (WHERE plan = 'Free')::int AS free_count,
                   count(*) FILTER (WHERE plan = 'Pro')::int AS pro_count,
                   count(*) FILTER (WHERE plan = 'Business')::int AS business_count
               FROM public.dm_business_accounts()"""
        ) or {}

        history_rows = await s.rows(
            "SELECT * FROM public.dm_subscription_history(NULL, 0)"
        )

    now = datetime.now(UTC)
    horizon = now + timedelta(days=14)

    grants = []
    expiring_in_14_days = []
    history = []

    for r in history_rows:
        expires = r.get("expires")
        if isinstance(expires, datetime) and expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        is_comp = bool(r.get("complimentary"))
        status = r.get("status")
        entry = {
            "user_id": str(r["user_id"]),
            "email": mask_email_hint(r.get("email")),
            "plan": r.get("plan"),
            "complimentary": is_comp,
            "status": status,
            "started": r.get("started"),
            "expires": expires,
        }
        history.append(entry)
        if is_comp and status == "active":
            grants.append(entry)
            if isinstance(expires, datetime) and now <= expires <= horizon:
                expiring_in_14_days.append(entry)

    return {
        "billing_enabled": billing_enabled,
        "billing_status": billing_status,
        "counts_by_plan": {
            "Free": int(counts_row.get("free_count") or 0),
            "Pro": int(counts_row.get("pro_count") or 0),
            "Business": int(counts_row.get("business_count") or 0),
        },
        "grants": grants,
        "expiring_in_14_days": expiring_in_14_days,
        "history": history[:20],
    }


@router.post("/admin/subscriptions/{uid}/extend")
async def extend_subscription(
    uid: UUID, body: ExtendSubscriptionBody, request: Request, u: CurrentUser
) -> dict:
    """Extend a user's complimentary grant by N days (admin+ + step-up)."""
    require_admin_role(u, "admin")
    if uid == u["id"]:
        raise HTTPException(403, "You cannot modify your own subscription.")
    if body.expected == "Free":
        raise HTTPException(422, "Only active paid/complimentary grants can be extended.")

    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        # Serialize with dm_access before reading the current grant's expiry.
        await s.rows("SELECT id FROM public.users WHERE id=:target FOR UPDATE", target=uid)
        result = await s.one(
            """WITH grant_end AS (
                   SELECT expires + CAST(:days AS integer) * interval '1 day' AS expiry
                   FROM public.dm_subscription_history(:target, 0)
                   WHERE status = 'active' AND complimentary AND plan = :expected
                     AND expires > now() AND expires < now() + interval '366 days'
                   LIMIT 1
               )
               SELECT CASE WHEN u.id IS NULL THEN 'missing'
                           WHEN u.role = 'admin' THEN 'forbidden'
                           WHEN g.expiry IS NULL THEN 'conflict'
                           ELSE public.dm_access(:target, :expected, :expected, g.expiry)
                      END AS status, g.expiry
               FROM (SELECT CAST(:target AS uuid) AS id) t
               LEFT JOIN public.users u ON u.id = t.id
               LEFT JOIN grant_end g ON true""",
            target=uid,
            expected=body.expected,
            days=body.days,
        )
        new_expiry = result.get("expiry")
        status = result.get("status") if result else None
        if status == "forbidden":
            raise HTTPException(403, "Administrator accounts are protected.")
        if status == "missing":
            raise HTTPException(404, "User not found.")
        if status != "ok":
            raise HTTPException(409, "Subscription state changed. Refresh and retry.")

        await write_admin_audit(
            s,
            u,
            request,
            "subscription.extend",
            target_id=str(uid),
            before_state={"plan": body.expected},
            after_state={"plan": body.expected, "days": body.days, "expires": new_expiry},
            reason=body.reason,
        )
    return {"ok": True, "user_id": str(uid), "plan": body.expected, "expires": new_expiry}


@router.post("/admin/subscriptions/{uid}/revoke")
async def revoke_subscription(
    uid: UUID, body: RevokeSubscriptionBody, request: Request, u: CurrentUser
) -> dict:
    """Revoke a user's complimentary grant back to Free (admin+ + step-up)."""
    require_admin_role(u, "admin")
    if uid == u["id"]:
        raise HTTPException(403, "You cannot revoke your own subscription.")
    if body.expected == "Free":
        raise HTTPException(422, "User is already on the Free plan.")

    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        result = await s.one(
            "SELECT public.dm_access(:target, :expected, 'Free', NULL) AS status",
            target=uid,
            expected=body.expected,
        )
        status = result.get("status") if result else None
        if status == "forbidden":
            raise HTTPException(403, "Administrator accounts are protected.")
        if status == "missing":
            raise HTTPException(404, "User not found.")
        if status != "ok":
            raise HTTPException(409, "Subscription state changed. Refresh and retry.")

        await write_admin_audit(
            s,
            u,
            request,
            "subscription.revoke",
            target_id=str(uid),
            before_state={"plan": body.expected},
            after_state={"plan": "Free"},
            reason=body.reason,
        )
    return {"ok": True, "user_id": str(uid), "plan": "Free"}
