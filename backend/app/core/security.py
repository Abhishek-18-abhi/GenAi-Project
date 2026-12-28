"""Session-bound tokens with single-use refresh nonces."""

from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..services.limits import limit
from .admin_auth import ADMIN_IDLE_TIMEOUT_SECONDS
from .config import settings
from .database import actor, db

key = settings.jwt_secret.get_secret_value()
bearer = HTTPBearer(auto_error=False)


def tokens(uid: UUID, sid: UUID, nonce: UUID) -> dict:
    """Issue an access/refresh pair."""
    now = datetime.now(UTC)
    return {
        kind + "_token": jwt.encode(
            {
                "sub": str(uid),
                "sid": str(sid),
                "jti": str(nonce),
                "kind": kind,
                "exp": now + ttl,
            },
            key,
            algorithm="HS256",
        )
        for kind, ttl in [
            ("access", timedelta(minutes=15)),
            ("refresh", timedelta(days=14)),
        ]
    }


def decode(token: str, kind: str) -> dict:
    try:
        data = jwt.decode(
            token,
            key,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "sid", "jti", "kind"]},
        )
        if data["kind"] != kind:
            raise ValueError
        return {
            "uid": UUID(data["sub"]),
            "sid": UUID(data["sid"]),
            "nonce": UUID(data["jti"]),
        }
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise HTTPException(401, "Please sign in again.") from None


async def user(
    request: Request,
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict:
    """Logout and refresh invalidate previous tokens immediately."""
    start = perf_counter()
    claims = decode(auth.credentials if auth else "", "access")
    async with db(claims["uid"]) as s:
        row = await s.one(
            """SELECT u.id,u.email,u.role,u.name,s.id sid,
          (SELECT jsonb_object_agg(key,value) FROM platform_settings
           WHERE key IN ('maintenance_mode','feature_flags')) controls,
          (coalesce(s.last_used_at,s.created_at)<now()-interval '5 minutes') AS touch_session,
          (u.last_active_at IS NULL OR u.last_active_at < now()-interval '10 minutes') AS touch
        FROM users u
        JOIN sessions s ON u.id=s.user_id WHERE u.id=:uid AND s.id=:sid AND s.nonce=:nonce
        AND NOT u.suspended AND expires_at>now() AND dm_session_ok(u.id,s.created_at)
        AND (NOT :managed OR u.neon_id IS NOT NULL)""",
            managed=bool(settings.neon_auth_base_url),
            **claims,
        )
        if not row:
            raise HTTPException(401, "Session expired.")
        if row["role"] == "admin":
            # Resolve the live rank on every request. Activity on another
            # device must never extend this session's idle deadline.
            admin = await s.one(
                """SELECT u.admin_role, coalesce(s.last_used_at,s.created_at) AS last_active_at
                   FROM users u JOIN sessions s ON s.user_id=u.id
                   WHERE u.id=:uid AND u.role='admin' AND NOT u.suspended AND s.id=:sid
                     AND s.nonce=:nonce AND coalesce(s.last_used_at,s.created_at)
                         >= now() - :idle * interval '1 second'""",
                **claims, idle=ADMIN_IDLE_TIMEOUT_SECONDS,
            )
            if not admin:
                raise HTTPException(401, "Administrator session expired. Sign in again.")
            row.update(admin)
        # Background bell refreshes must not keep unattended admin sessions
        # alive or make inactive devices appear active in the session list.
        polling = request.method == "GET" and request.url.path.rstrip("/") in {
            "/api/v1/notifications", "/api/v1/admin/notifications", "/api/v1/announcements/active",
        }
        if (row.pop("touch_session", False) or row["role"] == "admin") and not polling:
            await s.rows(
                """UPDATE sessions SET last_used_at=now()
                   WHERE id=:sid AND user_id=:uid AND nonce=:nonce
                     AND coalesce(last_used_at,created_at)<now()-interval '1 minute'""",
                **claims,
            )
        if row.pop("touch", False) and not polling:
            await s.rows("""UPDATE users SET last_active_at=now() WHERE id=:uid
                            AND (last_active_at IS NULL OR last_active_at<now()-interval '10 minutes')""",
                         uid=row["id"])
    actor.set(row["id"])
    await limit("account", str(row["id"]), 90)
    controls = row.pop("controls", None) or {}
    if row["role"] != "admin":
        path = request.url.path.partition("/api/v1/")[2].split("/")[0]
        feature = {"study": "study_center", "intelligence": "intelligence_hub",
                   "workspaces": "workspaces"}.get(path)
        if feature and (controls.get("feature_flags") or {}).get(feature) is False:
            raise HTTPException(503, "This feature is temporarily unavailable.")
        if (controls.get("maintenance_mode") or {}).get("enabled") and (
            request.method not in {"GET", "HEAD", "OPTIONS"} and
            path in {"documents", "chat", "workspaces", "intelligence", "study",
                     "summaries", "tools", "folders", "annotations"}
        ):
            raise HTTPException(503, "Maintenance in progress. Please try again later.")
    request.state.auth_ms = (perf_counter() - start) * 1000
    return row


CurrentUser = Annotated[dict, Depends(user)]
