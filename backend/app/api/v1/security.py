"""Phase 10: Security, session management, personal data export, privacy prefs, status, and admin monitoring."""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import text

from ...core.admin_auth import require_admin_role
from ...core.config import settings
from ...core.database import db
from ...core.security import CurrentUser

router = APIRouter()
logger = logging.getLogger(__name__)

APP_VERSION = "1.0"
ALLOWED_PRIVACY_KEYS = frozenset({"essential_only", "analytics_opt_in", "product_emails"})
FORBIDDEN_EXPORT_KEYS = frozenset(
    {"password_hash", "password", "nonce", "access_token", "refresh_token", "token", "secret"}
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_admin(u: dict, min_role: str = "viewer") -> None:
    require_admin_role(u, min_role)


def _ip_hint(request: Request | None) -> str | None:
    if request is None:
        return None
    raw = request.client.host if getattr(request, "client", None) else ""
    if os.getenv("VERCEL"):
        raw = request.headers.get("x-vercel-forwarded-for", raw).split(",")[0].strip()
    try:
        address = ip_address(raw)
    except ValueError:
        return None
    if address.version == 6:
        return ":".join(address.exploded.split(":")[:2]) + "::*"
    return ".".join(str(address).split(".")[:2]) + ".*.*"


def _ua_hint(request: Request | None) -> str | None:
    """Keep recognizable device families without persisting arbitrary header content."""
    if request is None:
        return None
    ua = request.headers.get("user-agent", "").lower()
    browser = next((label for token, label in (
        ("edg/", "Edge"), ("firefox/", "Firefox"), ("chrome/", "Chrome"),
        ("safari/", "Safari"), ("python-requests/", "Python client"),
    ) if token in ua), "Unknown browser")
    platform = next((token for token in ("Android", "iPhone", "iPad", "Windows", "Macintosh", "Linux")
                     if token.lower() in ua), None)
    return f"{browser} on {platform}" if platform else browser


async def _log_security_event(
    s: Any,
    uid: UUID,
    event_type: str,
    summary: str,
    request: Request | None = None,
    metadata: dict[str, Any] | None = None,
    notice: str | None = None,
) -> None:
    if notice:
        await s.rows(
            """INSERT INTO public.notifications(user_id,kind,title,body)
               VALUES (:uid,'system',:title,:body)""",
            uid=uid, title=notice, body=summary,
        )
    await s.execute(
        text(
            """INSERT INTO public.user_security_events
               (user_id, event_type, summary, ip_hint, user_agent, metadata)
               VALUES (:uid, :event_type, :summary, :ip_hint, :user_agent, CAST(:metadata AS jsonb))"""
        ),
        {
            "uid": uid,
            "event_type": event_type[:80],
            "summary": summary[:400],
            "ip_hint": _ip_hint(request),
            "user_agent": _ua_hint(request),
            "metadata": json.dumps(metadata or {}),
        },
    )


def _strip_secrets(obj: Any) -> Any:
    """Recursively remove any sensitive keys from exported dicts/lists."""
    if isinstance(obj, dict):
        return {
            k: _strip_secrets(v)
            for k, v in obj.items()
            if k.lower() not in FORBIDDEN_EXPORT_KEYS
        }
    if isinstance(obj, list):
        return [_strip_secrets(item) for item in obj]
    return obj


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


async def _safe_count(s: Any, sql: str, **params: Any) -> int:
    try:
        async with s.begin_nested():
            row = await s.one(sql, **params)
            return int(row.get("c", 0)) if row else 0
    except Exception:  # noqa: BLE001 - defensive for partial schemas
        return 0


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class RevokeAllBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    keep_current: bool = False


class PrivacyUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    privacy_prefs: dict[str, bool] | None = None
    retention_days: int | None = None

    @field_validator("privacy_prefs")
    @classmethod
    def check_privacy_keys(cls, value: dict[str, bool] | None) -> dict[str, bool] | None:
        if value is None:
            return None
        unknown = set(value.keys()) - ALLOWED_PRIVACY_KEYS
        if unknown:
            raise ValueError(f"Unsupported privacy preference keys: {', '.join(sorted(unknown))}")
        return value

    @field_validator("retention_days")
    @classmethod
    def check_retention_days(cls, value: int | None) -> int | None:
        if value is None or value == 0:
            return value
        if value < 7 or value > 3650:
            raise ValueError("retention_days must be null, 0 (indefinite), or between 7 and 3650.")
        return value


# ---------------------------------------------------------------------------
# 10.1 Session Management & Security Center
# ---------------------------------------------------------------------------


@router.get("/auth/sessions")
async def list_sessions(u: CurrentUser) -> dict:
    """List current user's active sessions. Never returns tokens, nonces, or hashes."""
    current_sid = str(u["sid"])
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, label, user_agent, ip_hint, created_at, last_used_at, expires_at
               FROM public.sessions
               WHERE user_id = :uid AND expires_at > now()
               ORDER BY coalesce(last_used_at, created_at) DESC, created_at DESC""",
            uid=u["id"],
        )
    items = []
    for row in rows:
        sid = str(row["id"])
        items.append(
            {
                "id": sid,
                "label": row.get("label"),
                "user_agent": row.get("user_agent"),
                "ip_hint": row.get("ip_hint"),
                "created_at": _json_safe(row.get("created_at")),
                "last_used_at": _json_safe(row.get("last_used_at")),
                "expires_at": _json_safe(row.get("expires_at")),
                "is_current": sid == current_sid,
            }
        )
    return {"items": items, "count": len(items)}


@router.delete("/auth/sessions/{sid}")
async def revoke_session(sid: UUID, request: Request, u: CurrentUser) -> dict:
    """Revoke one of the current user's sessions. Returns 404 if missing or foreign."""
    async with db(u["id"]) as s:
        deleted = await s.one(
            """DELETE FROM public.sessions
               WHERE id = :sid AND user_id = :uid
               RETURNING id""",
            sid=sid,
            uid=u["id"],
        )
        if not deleted:
            raise HTTPException(404, "Session not found.")
        await _log_security_event(
            s,
            u["id"],
            "session.revoked",
            "Revoked an active session.",
            request=request,
            metadata={"session_id": str(sid), "was_current": sid == u["sid"]},
        )
    return {"ok": True, "revoked_id": str(sid)}


@router.post("/auth/sessions/revoke-all")
async def revoke_all_sessions(
    request: Request,
    u: CurrentUser,
    body: RevokeAllBody | None = None,
) -> dict:
    """Revoke all active sessions for the current user (optionally keeping current)."""
    keep_current = bool(body.keep_current) if body else False
    async with db(u["id"]) as s:
        if keep_current:
            rows = await s.rows(
                """DELETE FROM public.sessions
                   WHERE user_id = :uid AND id <> :sid
                   RETURNING id""",
                uid=u["id"],
                sid=u["sid"],
            )
        else:
            rows = await s.rows(
                """DELETE FROM public.sessions
                   WHERE user_id = :uid
                   RETURNING id""",
                uid=u["id"],
            )
        revoked_count = len(rows)
        await _log_security_event(
            s,
            u["id"],
            "session.revoke_all",
            f"Revoked {revoked_count} active session(s).",
            request=request,
            metadata={"revoked_count": revoked_count, "kept_current": keep_current},
        )
    return {"ok": True, "revoked_count": revoked_count, "kept_current": keep_current}


@router.get("/auth/security-events")
async def list_security_events(
    u: CurrentUser,
    limit: int = Query(default=25, ge=1, le=100),
) -> dict:
    """Return recent security events for the current user."""
    async with db(u["id"]) as s:
        rows = await s.rows(
            """SELECT id, event_type, summary, ip_hint, user_agent, metadata, created_at
               FROM public.user_security_events
               WHERE user_id = :uid
               ORDER BY created_at DESC, id DESC
               LIMIT :limit""",
            uid=u["id"],
            limit=limit,
        )
    return {"items": [_json_safe(r) for r in rows]}


@router.get("/auth/security-status")
async def security_status(u: CurrentUser) -> dict:
    """Honest MFA/2FA status & managed-auth guidance with no custom TOTP/crypto."""
    managed = bool(settings.neon_auth_base_url)
    async with db(u["id"]) as s:
        profile = await s.one(
            """SELECT verified_at, privacy_prefs, retention_days
               FROM public.users WHERE id = :uid""",
            uid=u["id"],
        )
        session_count = await _safe_count(
            s,
            "SELECT count(*)::int AS c FROM public.sessions WHERE user_id = :uid AND expires_at > now()",
            uid=u["id"],
        )
    email_verified = bool(profile and profile.get("verified_at"))
    return {
        "mfa_enabled": False,
        "mfa_supported": False,
        "mfa_guidance": (
            "DocuMind does not enforce MFA. When using managed Google sign-in, "
            "you can enable Google 2-Step Verification. This does not protect password sign-in."
        ),
        "auth_provider": "managed_neon_auth" if managed else "local_password",
        "password_change_available": managed,
        "password_reset_available": managed,
        "email_verified": email_verified,
        "active_sessions": session_count,
        "privacy_prefs": (profile.get("privacy_prefs") if profile else None) or {},
        "retention_days": profile.get("retention_days") if profile else None,
    }


# ---------------------------------------------------------------------------
# 10.2 Personal Data Export & Privacy Preferences
# ---------------------------------------------------------------------------


@router.get("/account/export")
async def export_account_data(u: CurrentUser) -> dict:
    """Export the current user's personal data as privacy-safe JSON (no secrets or hashes)."""
    uid = u["id"]
    async with db(uid) as s:
        profile = await s.one(
            """SELECT id, email, name, role, verified_at, preferences,
                      privacy_prefs, retention_days
               FROM public.users
               WHERE id = :uid""",
            uid=uid,
        )
        documents = await s.rows(
            """SELECT id, filename, page_count, status, category, tags,
                      is_favorite, folder_id, created_at, updated_at
               FROM public.documents
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        folders = await s.rows(
            """SELECT id, parent_id, kind, name, created_at
               FROM public.folders
               WHERE user_id = :uid
               ORDER BY created_at ASC""",
            uid=uid,
        )
        annotations = await s.rows(
            """SELECT id, document_id, page_number, kind, content, quote, created_at
               FROM public.annotations
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        conversations = await s.rows(
            """SELECT id, document_id, title, folder_id, is_pinned, created_at, updated_at
               FROM public.conversations
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        messages = await s.rows(
            """SELECT id, conversation_id, role, content, citations, model,
                      tokens, is_saved, feedback, created_at
               FROM public.messages
               WHERE user_id = :uid
               ORDER BY created_at ASC""",
            uid=uid,
        )
        summaries = await s.rows(
            """SELECT id, filename, summaries, updated_at
               FROM public.documents
               WHERE user_id = :uid AND summaries IS NOT NULL
               ORDER BY updated_at DESC""",
            uid=uid,
        )
        study_materials = await s.rows(
            """SELECT id, document_id, kind, title, content AS payload, created_at
               FROM public.study_materials
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        flashcards = await s.rows(
            """SELECT id, document_id, prompt AS front, answer AS back, ease, interval_days, due_at, created_at
               FROM public.flashcards
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        tickets = await s.rows(
            """SELECT id, subject, message, category, status, created_at, updated_at
               FROM public.support_tickets
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        receipts = await s.rows(
            """SELECT id, amount_minor, currency, provider, status, created_at
               FROM public.payments
               WHERE user_id = :uid
               ORDER BY created_at DESC""",
            uid=uid,
        )
        security_events = await s.rows(
            """SELECT id, event_type, summary, ip_hint, user_agent, metadata, created_at
               FROM public.user_security_events
               WHERE user_id = :uid
               ORDER BY created_at DESC
               LIMIT 200""",
            uid=uid,
        )

    payload = {
        "exported_at": datetime.now(UTC).isoformat(),
        "version": APP_VERSION,
        "profile": _json_safe(profile),
        "privacy_prefs": _json_safe(profile.get("privacy_prefs") if profile else {}),
        "retention_days": profile.get("retention_days") if profile else None,
        "documents": _json_safe(documents),
        "folders": _json_safe(folders),
        "annotations": _json_safe(annotations),
        "conversations": _json_safe(conversations),
        "messages": _json_safe(messages),
        "summaries": _json_safe(summaries),
        "study_items": {
            "materials": _json_safe(study_materials),
            "flashcards": _json_safe(flashcards),
        },
        "tickets": _json_safe(tickets),
        "receipts": _json_safe(receipts),
        "security_events": _json_safe(security_events),
    }
    return _strip_secrets(payload)


@router.patch("/account/privacy")
async def update_privacy_prefs(
    body: PrivacyUpdateBody, request: Request, u: CurrentUser
) -> dict:
    """Update allowlisted privacy preferences and data retention days for the current user."""
    payload = body.model_dump(exclude_unset=True)
    if not payload:
        raise HTTPException(422, "Provide at least one privacy setting to update.")

    async with db(u["id"]) as s:
        current = await s.one(
            "SELECT privacy_prefs, retention_days FROM public.users WHERE id = :uid",
            uid=u["id"],
        )
        prefs = dict(current.get("privacy_prefs") or {})
        retention_days = current.get("retention_days")

        if "privacy_prefs" in payload and payload["privacy_prefs"] is not None:
            prefs.update(payload["privacy_prefs"])
        if "retention_days" in payload:
            retention_days = payload["retention_days"]

        updated = await s.one(
            """UPDATE public.users
               SET privacy_prefs = CAST(:prefs AS jsonb),
                   retention_days = :retention_days
               WHERE id = :uid
               RETURNING privacy_prefs, retention_days""",
            uid=u["id"],
            prefs=json.dumps(prefs),
            retention_days=retention_days,
        )
        await _log_security_event(
            s,
            u["id"],
            "privacy.updated",
            "Updated privacy preferences or data retention setting.",
            request=request,
            metadata={"fields": sorted(payload.keys()), "retention_days": retention_days},
        )
    return {
        "ok": True,
        "privacy_prefs": (updated.get("privacy_prefs") if updated else prefs) or {},
        "retention_days": updated.get("retention_days") if updated else retention_days,
    }


# ---------------------------------------------------------------------------
# 10.3 Public Service Status & Admin Operational Monitoring
# ---------------------------------------------------------------------------


@router.get("/status")
async def public_status(request: Request = None) -> dict:
    """Public read-only, privacy-safe service status. No secrets, PII, URLs, or stack traces."""
    db_status = "operational"
    try:
        if request is None or not getattr(request.state, "database_checked", False):
            async with db() as s:
                await s.one("SELECT 1 AS ok")
    except Exception:  # noqa: BLE001 - never expose exception details publicly
        db_status = "degraded"
    overall = "ok" if db_status == "operational" else "degraded"
    return {
        "status": overall,
        "version": APP_VERSION,
        "components": {
            "api": "operational",
            "database": db_status,
        },
        "timestamp": datetime.now(UTC).isoformat(),
    }


@router.get("/admin/monitoring")
async def admin_monitoring(u: CurrentUser) -> dict:
    """Admin-only structured operational metrics. Privacy-safe (no emails or doc text)."""
    from ...core.operations import budget_warning, snapshot

    _require_admin(u)
    async with db(u["id"]) as s:
        # Never treat a tenant-scoped direct table scan as a platform total.
        data = await s.one(
            """SELECT public.dm_management_report() AS report, b.total, b.spend,
                      (SELECT count(*) FROM public.sessions
                       WHERE user_id=:uid AND expires_at>now()) AS sessions,
                      count(j.document_id) AS failed_jobs,
                      count(d.id) FILTER (WHERE d.status='failed') AS failed_docs
               FROM public.dm_budget() b
               LEFT JOIN public.ingestion_jobs j ON j.user_id=:uid AND j.state='failed'
                   AND j.updated_at>=now()-interval '24 hours'
               LEFT JOIN public.documents d ON d.id=j.document_id AND d.user_id=:uid
               GROUP BY b.total,b.spend""",
            uid=u["id"],
        )
        if not data.get("report"):
            raise HTTPException(503, "Monitoring temporarily unavailable.")
        events = await s.rows(
            """SELECT event_type, count(*)::int AS count FROM public.user_security_events
               WHERE user_id=:uid AND created_at>=now()-interval '24 hours'
               GROUP BY event_type ORDER BY count DESC, event_type""",
            uid=u["id"],
        )
    report = data["report"]
    queue = report["indexing"]
    monthly = {"tokens": int(data["total"]), "micros": int(data["spend"])}
    alerts = []
    if budget_warning(**monthly):
        alerts.append("ai_budget_pressure")
    if queue["failed"]:
        alerts.append("failed_documents")
    return {
        "status": "ok",
        "timestamp": datetime.now(UTC).isoformat(),
        "counts": {
            "users": report["registrations"]["total"],
            "documents": sum(queue[key] for key in ("success", "failed", "in_progress")),
            **{key: report["features"][key] for key in ("conversations", "messages", "workspaces", "support_tickets")},
        },
        "queue": queue,
        "storage_bytes": report["storage_bytes"],
        "assistant_latency_ms_30d": report["latency_ms"],
        "monthly_ai_reservations": monthly,
        "alerts": alerts,
        "instance": snapshot(),
        "account_scope": "current_administrator",
        "recent_failures_24h": {
            "ingestion_jobs": data["failed_jobs"],
            "documents": data["failed_docs"],
        },
        "active_sessions": data["sessions"],
        "security_events_24h": {
            "total": sum(item["count"] for item in events),
            "by_type": events[:25],
        },
    }
