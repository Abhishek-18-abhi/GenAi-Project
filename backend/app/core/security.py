"""Session-bound tokens with single-use refresh nonces."""

from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..services.limits import limit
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
    async with db() as s:
        row = await s.one(
            """SELECT u.id,u.email,u.role,u.name,s.id sid FROM users u
        JOIN sessions s ON u.id=s.user_id WHERE u.id=:uid AND s.id=:sid AND s.nonce=:nonce
        AND expires_at>now() AND dm_session_ok(u.id,s.created_at) AND (NOT :managed OR u.neon_id IS NOT NULL)""",
            managed=bool(settings.neon_auth_base_url),
            **claims,
        )
        if not row:
            raise HTTPException(401, "Session expired.")
    actor.set(row["id"])
    await limit("account", str(row["id"]), 90)
    request.state.auth_ms = (perf_counter() - start) * 1000
    return row


CurrentUser = Annotated[dict, Depends(user)]
