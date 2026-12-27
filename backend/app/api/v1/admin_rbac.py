"""Admin RBAC team management, step-up authentication, TOTP MFA, metadata search, and notifications."""

from __future__ import annotations

import json
from typing import Literal
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ...core.admin_auth import (
    STEP_UP_TTL_SECONDS,
    decrypt_secret,
    encrypt_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_recovery_code,
    mask_email_hint,
    require_admin_role,
    require_step_up,
    totp_uri,
    verify_and_consume_recovery_code,
    verify_totp,
    write_admin_audit,
)
from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser
from ...schemas.requests import Credentials
from ...services.neon_identity import authenticate

router = APIRouter()
_hasher = PasswordHasher()

AdminRole = Literal["owner", "admin", "support", "viewer"]


class RoleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    admin_role: AdminRole
    reason: str | None = Field(default=None, max_length=240)


class StepUpBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str | None = Field(default=None, max_length=256)
    code: str | None = Field(default=None, max_length=32)


class MfaCodeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=32)


async def _fetch_session_step_up(s, u: dict):
    row = await s.one(
        "SELECT admin_step_up_at FROM public.sessions WHERE id = :sid AND user_id = :uid",
        sid=u.get("sid"),
        uid=u["id"],
    )
    return row.get("admin_step_up_at") if row else None


@router.get("/admin/team")
async def list_admin_team(u: CurrentUser) -> dict:
    """List platform administrators (owner only). Emails are masked."""
    require_admin_role(u, "owner")
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, name, email,
                      coalesce(admin_role, 'owner') AS admin_role,
                      coalesce(admin_mfa_enabled, false) AS admin_mfa_enabled,
                      last_active_at
               FROM public.users
               WHERE role = 'admin'
               ORDER BY last_active_at DESC NULLS LAST, id"""
        )
    items = [
        {
            "id": str(r["id"]),
            "name": r.get("name"),
            "email": mask_email_hint(r.get("email")),
            "admin_role": r.get("admin_role") or "owner",
            "admin_mfa_enabled": bool(r.get("admin_mfa_enabled")),
            "last_active_at": r.get("last_active_at"),
        }
        for r in rows
    ]
    return {"items": items}


@router.get("/admin/team/sessions")
async def list_admin_team_sessions(u: CurrentUser) -> dict:
    """List active sessions across platform admin accounts (owner only, no tokens/hashes)."""
    require_admin_role(u, "owner")
    current_sid = str(u.get("sid")) if u.get("sid") is not None else None
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT sess.id,
                      sess.user_id,
                      usr.name AS admin_name,
                      usr.email,
                      coalesce(usr.admin_role, 'owner') AS admin_role,
                      sess.label,
                      sess.user_agent,
                      sess.ip_hint,
                      sess.created_at,
                      sess.last_used_at,
                      sess.expires_at
               FROM public.sessions sess
               JOIN public.users usr ON usr.id = sess.user_id
               WHERE usr.role = 'admin'
                 AND sess.expires_at > now()
               ORDER BY sess.last_used_at DESC NULLS LAST, sess.created_at DESC"""
        )
    items = [
        {
            "id": str(r["id"]),
            "user_id": str(r["user_id"]),
            "admin_name": r.get("admin_name"),
            "email": mask_email_hint(r.get("email")),
            "admin_role": r.get("admin_role") or "owner",
            "label": r.get("label"),
            "user_agent": r.get("user_agent"),
            "ip_hint": r.get("ip_hint"),
            "created_at": r.get("created_at"),
            "last_used_at": r.get("last_used_at"),
            "expires_at": r.get("expires_at"),
            "is_current": current_sid is not None and str(r["id"]) == current_sid,
        }
        for r in rows
    ]
    return {"items": items}


@router.delete("/admin/team/sessions/{sid}")
async def revoke_admin_team_session(
    sid: UUID, request: Request, u: CurrentUser
) -> dict:
    """Revoke an active admin session (owner + step-up). 404 if missing or non-admin."""
    require_admin_role(u, "owner")
    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        target = await s.one(
            """SELECT sess.id, sess.user_id, usr.role,
                      coalesce(usr.admin_role, 'owner') AS admin_role
               FROM public.sessions sess
               JOIN public.users usr ON usr.id = sess.user_id
               WHERE sess.id = :sid""",
            sid=sid,
        )
        if not target or target.get("role") != "admin":
            raise HTTPException(404, "Admin session not found.")

        await s.rows("DELETE FROM public.sessions WHERE id = :sid", sid=sid)
        await write_admin_audit(
            s,
            u,
            request,
            "admin.session.revoke",
            target_id=str(sid),
            before_state={
                "user_id": str(target["user_id"]),
                "admin_role": target.get("admin_role") or "owner",
            },
            after_state={"revoked": True},
        )
    return {
        "ok": True,
        "id": str(sid),
        "revoked": True,
        "is_current": str(sid) == str(u.get("sid")),
    }


@router.patch("/admin/team/{uid}/role")
async def update_admin_role(
    uid: UUID, body: RoleUpdate, request: Request, u: CurrentUser
) -> dict:
    """Update an administrator's role (owner + step-up). Cannot demote self or last owner."""
    require_admin_role(u, "owner")
    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)

        target = await s.one(
            """SELECT id, email, role, coalesce(admin_role, 'owner') AS admin_role, suspended
               FROM public.users
               WHERE id = :uid""",
            uid=uid,
        )
        if not target or target.get("role") != "admin":
            raise HTTPException(404, "Administrator not found.")

        current_role = target.get("admin_role") or "owner"
        new_role = body.admin_role

        if str(uid) == str(u["id"]) and new_role != "owner":
            raise HTTPException(403, "You cannot demote yourself.")

        if current_role == "owner" and new_role != "owner":
            owners = await s.one(
                """SELECT count(*)::int AS cnt
                   FROM public.users
                   WHERE role = 'admin' AND NOT suspended
                     AND coalesce(admin_role, 'owner') = 'owner'"""
            )
            if not owners or owners["cnt"] <= 1:
                raise HTTPException(409, "Cannot demote the last owner.")

        await s.rows(
            "UPDATE public.users SET admin_role = :admin_role WHERE id = :uid",
            admin_role=new_role,
            uid=uid,
        )
        if new_role != current_role:
            await s.rows("DELETE FROM public.sessions WHERE user_id = :uid", uid=uid)

        await write_admin_audit(
            s,
            u,
            request,
            "admin.role.update",
            target_id=str(uid),
            before_state={"admin_role": current_role},
            after_state={"admin_role": new_role, "sessions_revoked": new_role != current_role},
            reason=body.reason,
        )
    return {
        "ok": True,
        "id": str(uid),
        "admin_role": new_role,
        "sessions_revoked": new_role != current_role,
    }


@router.post("/admin/step-up")
async def admin_step_up(body: StepUpBody, request: Request, u: CurrentUser) -> dict:
    """Re-authenticate an admin session via password or TOTP/recovery code."""
    require_admin_role(u, "viewer")
    if not body.password and not body.code:
        raise HTTPException(422, "Provide your password or a verification code.")

    verified = False
    used_method: str | None = None
    async with db(u["id"]) as s:
        if settings.neon_auth_base_url:
            row = await s.one(
                """SELECT email,
                          coalesce(admin_mfa_enabled, false) AS admin_mfa_enabled,
                          admin_mfa_secret_enc,
                          coalesce(admin_mfa_recovery_hashes, '[]'::jsonb) AS admin_mfa_recovery_hashes
                   FROM public.users
                   WHERE id = :uid""",
                uid=u["id"],
            )
        else:
            row = await s.one(
                """SELECT email,
                          password_hash,
                          coalesce(admin_mfa_enabled, false) AS admin_mfa_enabled,
                          admin_mfa_secret_enc,
                          coalesce(admin_mfa_recovery_hashes, '[]'::jsonb) AS admin_mfa_recovery_hashes
                   FROM public.users
                   WHERE id = :uid""",
                uid=u["id"],
            )
        if not row:
            raise HTTPException(404, "Account not found.")

        if body.password:
            if settings.neon_auth_base_url:
                try:
                    auth_uid = await authenticate(
                        "login",
                        Credentials(email=row.get("email") or u.get("email") or "", password=body.password),
                    )
                    if str(auth_uid) == str(u["id"]):
                        verified = True
                        used_method = "password"
                except HTTPException:
                    verified = False
            elif row.get("password_hash"):
                try:
                    _hasher.verify(row["password_hash"], body.password)
                    verified = True
                    used_method = "password"
                except (VerificationError, InvalidHashError):
                    verified = False

        if not verified and body.code and row.get("admin_mfa_enabled"):
            enc = row.get("admin_mfa_secret_enc")
            if enc:
                try:
                    secret = decrypt_secret(enc)
                    if verify_totp(secret, body.code):
                        verified = True
                        used_method = "totp"
                except ValueError:
                    verified = False
            if not verified:
                hashes = row.get("admin_mfa_recovery_hashes") or []
                matched, remaining = verify_and_consume_recovery_code(hashes, body.code)
                if matched:
                    verified = True
                    used_method = "recovery_code"
                    await s.rows(
                        """UPDATE public.users
                           SET admin_mfa_recovery_hashes = CAST(:hashes AS jsonb)
                           WHERE id = :uid""",
                        hashes=json.dumps(remaining),
                        uid=u["id"],
                    )

        if not verified:
            raise HTTPException(403, "Re-authentication failed.")

        await s.rows(
            "UPDATE public.sessions SET admin_step_up_at = now() WHERE id = :sid AND user_id = :uid",
            sid=u.get("sid"),
            uid=u["id"],
        )
        await write_admin_audit(
            s,
            u,
            request,
            "admin.step_up",
            target_id=str(u["id"]),
            after_state={"method": used_method},
        )
    return {"ok": True, "expires_in_seconds": STEP_UP_TTL_SECONDS}


@router.get("/admin/mfa/status")
async def admin_mfa_status(u: CurrentUser) -> dict:
    """Return current admin MFA enrollment status."""
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        row = await s.one(
            """SELECT coalesce(admin_mfa_enabled, false) AS enabled,
                      coalesce(jsonb_array_length(admin_mfa_recovery_hashes), 0) AS recovery_codes_remaining
               FROM public.users
               WHERE id = :uid""",
            uid=u["id"],
        )
    return {
        "enabled": bool(row.get("enabled")) if row else False,
        "recovery_codes_remaining": int(row.get("recovery_codes_remaining") or 0)
        if row
        else 0,
    }


@router.post("/admin/mfa/enroll")
async def admin_mfa_enroll(request: Request, u: CurrentUser) -> dict:
    """Begin admin TOTP MFA enrollment and return one-time recovery codes."""
    require_admin_role(u, "viewer")
    secret = generate_totp_secret()
    recovery_codes = generate_recovery_codes(8)
    recovery_hashes = [hash_recovery_code(c) for c in recovery_codes]
    enc = encrypt_secret(secret)
    uri = totp_uri(secret, u.get("email") or "admin")
    async with db(u["id"]) as s:
        await s.rows(
            """UPDATE public.users
               SET admin_mfa_enabled = false,
                   admin_mfa_secret_enc = :enc,
                   admin_mfa_recovery_hashes = CAST(:hashes AS jsonb)
               WHERE id = :uid""",
            enc=enc,
            hashes=json.dumps(recovery_hashes),
            uid=u["id"],
        )
        await write_admin_audit(
            s,
            u,
            request,
            "admin.mfa.enroll",
            target_id=str(u["id"]),
            after_state={"enrolled": False, "recovery_codes_issued": len(recovery_codes)},
        )
    return {
        "secret": secret,
        "otpauth_uri": uri,
        "recovery_codes": recovery_codes,
    }


@router.post("/admin/mfa/verify")
async def admin_mfa_verify(body: MfaCodeBody, request: Request, u: CurrentUser) -> dict:
    """Verify a TOTP code and enable admin MFA."""
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        row = await s.one(
            "SELECT admin_mfa_secret_enc FROM public.users WHERE id = :uid",
            uid=u["id"],
        )
        enc = row.get("admin_mfa_secret_enc") if row else None
        if not enc:
            raise HTTPException(400, "MFA enrollment has not been started.")
        try:
            secret = decrypt_secret(enc)
        except ValueError:
            raise HTTPException(400, "MFA secret is invalid; please re-enroll.") from None
        if not verify_totp(secret, body.code):
            raise HTTPException(400, "Invalid verification code.")
        await s.rows(
            "UPDATE public.users SET admin_mfa_enabled = true WHERE id = :uid",
            uid=u["id"],
        )
        await s.rows(
            "UPDATE public.sessions SET admin_step_up_at = now() WHERE id = :sid AND user_id = :uid",
            sid=u.get("sid"),
            uid=u["id"],
        )
        await write_admin_audit(
            s,
            u,
            request,
            "admin.mfa.enable",
            target_id=str(u["id"]),
            after_state={"admin_mfa_enabled": True},
        )
    return {"ok": True, "enabled": True}


@router.post("/admin/mfa/disable")
async def admin_mfa_disable(request: Request, u: CurrentUser) -> dict:
    """Disable admin MFA (requires step-up authentication)."""
    require_admin_role(u, "viewer")
    async with db(u["id"]) as s:
        step_up_at = await _fetch_session_step_up(s, u)
        require_step_up(u, step_up_at)
        await s.rows(
            """UPDATE public.users
               SET admin_mfa_enabled = false,
                   admin_mfa_secret_enc = NULL,
                   admin_mfa_recovery_hashes = '[]'::jsonb
               WHERE id = :uid""",
            uid=u["id"],
        )
        await write_admin_audit(
            s,
            u,
            request,
            "admin.mfa.disable",
            target_id=str(u["id"]),
            after_state={"admin_mfa_enabled": False},
        )
    return {"ok": True, "enabled": False}


@router.get("/admin/search")
async def admin_metadata_search(
    u: CurrentUser,
    q: str = Query(default="", max_length=120, pattern=r"^[^\x00]*$"),
) -> dict:
    """Metadata-only search across users, tickets, and inquiries (zero doc/chat text)."""
    require_admin_role(u, "viewer")
    term = q.strip()
    if not term:
        return {"users": [], "tickets": [], "inquiries": []}
    async with db(u["id"]) as s:
        user_rows = await s.rows(
            """SELECT id, name, email, role, suspended
               FROM public.users
               WHERE strpos(lower(concat_ws(' ', id::text, name, email)), lower(:q)) > 0
               ORDER BY created_at DESC LIMIT 10""",
            q=term,
        )
        ticket_rows = await s.rows(
            """SELECT t.id, t.subject, t.status, t.priority, t.created_at, u.email
               FROM public.support_tickets t
               LEFT JOIN public.users u ON u.id = t.user_id
               WHERE strpos(lower(concat_ws(' ', t.id::text, t.subject, t.status)), lower(:q)) > 0
               ORDER BY t.created_at DESC LIMIT 10""",
            q=term,
        )
        inquiry_rows = await s.rows(
            """SELECT i.id, i.organization, i.handled, i.created_at, a.email
               FROM public.team_inquiries i
               JOIN public.users a ON a.id = i.user_id
               WHERE strpos(lower(concat_ws(' ', i.id::text, i.organization, a.email)), lower(:q)) > 0
               ORDER BY i.created_at DESC LIMIT 10""",
            q=term,
        )
    return {
        "users": [
            {
                "id": str(r["id"]),
                "name": r.get("name"),
                "email": mask_email_hint(r.get("email")),
                "role": r.get("role"),
                "suspended": bool(r.get("suspended")),
            }
            for r in user_rows
        ],
        "tickets": [
            {
                "id": str(r["id"]),
                "subject": r.get("subject"),
                "status": r.get("status"),
                "priority": r.get("priority"),
                "email": mask_email_hint(r.get("email")),
                "created_at": r.get("created_at"),
            }
            for r in ticket_rows
        ],
        "inquiries": [
            {
                "id": str(r["id"]),
                "organization": r.get("organization"),
                "handled": bool(r.get("handled")),
                "email": mask_email_hint(r.get("email")),
                "created_at": r.get("created_at"),
            }
            for r in inquiry_rows
        ],
    }


@router.get("/admin/notifications")
async def admin_notifications(u: CurrentUser) -> dict:
    """Counts of open/new support tickets and inquiries for the admin bell."""
    require_admin_role(u, "support")
    async with db(u["id"]) as s:
        tickets = await s.one(
            """SELECT count(*)::int AS open_count,
                      count(*) FILTER (WHERE status = 'open')::int AS new_count
               FROM public.support_tickets
               WHERE status IN ('open', 'in_progress', 'awaiting_user')"""
        )
        inquiries = await s.one(
            """SELECT count(*)::int AS open_count
               FROM public.team_inquiries
               WHERE NOT handled"""
        )
    open_tickets = int(tickets.get("open_count") or 0) if tickets else 0
    new_tickets = int(tickets.get("new_count") or 0) if tickets else 0
    open_inquiries = int(inquiries.get("open_count") or 0) if inquiries else 0
    return {
        "open_tickets": open_tickets,
        "new_tickets": new_tickets,
        "open_inquiries": open_inquiries,
        "total": open_tickets + open_inquiries,
    }
