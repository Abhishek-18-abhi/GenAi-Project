"""Shared fixed windows. Never store raw IP addresses or email addresses."""

import hmac
import os
import secrets

from fastapi import HTTPException, Request

from ..core.config import settings
from ..core.database import db


async def limit(kind: str, key: str, maximum: int) -> None:
    digest = hmac.digest(
        settings.jwt_secret.get_secret_value().encode(),
        f"limit:{kind}:{key}".encode(),
        "sha256",
    ).hex()
    async with db() as s:
        if not secrets.randbelow(100):
            await s.rows(
                "DELETE FROM limit_windows WHERE bucket IN (SELECT bucket FROM limit_windows WHERE expires_at<now() LIMIT 500 FOR UPDATE SKIP LOCKED)"
            )
        row = await s.one(
            """INSERT INTO limit_windows AS w VALUES(:bucket,now()+interval '1 minute',1)
        ON CONFLICT(bucket) DO UPDATE SET hits=CASE WHEN w.expires_at<=now() THEN 1 ELSE w.hits+1 END,
        expires_at=CASE WHEN w.expires_at<=now() THEN excluded.expires_at ELSE w.expires_at END RETURNING hits""",
            bucket=digest,
        )
    if row["hits"] > maximum:
        raise HTTPException(429, "Too many requests. Try again in a minute.")


async def by_ip(request: Request) -> None:
    path = request.url.path
    if not path.startswith("/api/v1/") or path in (
        "/api/v1/billing/webhook",
        "/api/v1/internal/index",
    ):
        return
    ip = request.client.host if request.client else "unknown"
    if os.getenv("VERCEL"):
        ip = request.headers.get("x-vercel-forwarded-for", ip).split(",")[0].strip()
    auth = path.startswith("/api/v1/auth/") and request.method == "POST"
    await limit("auth-ip" if auth else "ip", ip, 30 if auth else 180)
    # A committed limit-window update is already a fresh database check.
    request.state.database_checked = True
