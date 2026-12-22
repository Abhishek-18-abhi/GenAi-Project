"""Exchange a managed Better Auth session for an application identity."""

import asyncio
import hmac
import json
import os
import subprocess
import time
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from ..core.config import settings
from ..core.database import db
from ..schemas.requests import Address, Credentials, Verification


def exchange(action: str, body: Credentials | Address | dict) -> dict:
    """Pass credentials via a private pipe, never argv, log messages or a shell."""
    if isinstance(body, dict):
        credentials = body
    else:
        credentials = body.model_dump()
        credentials["email"] = body.email.lower()
    if isinstance(body, Credentials):
        credentials["password"] = body.password.get_secret_value()
    elif isinstance(body, Verification):
        credentials["otp"] = body.otp.get_secret_value()
    if os.getenv("VERCEL"):
        payload = json.dumps(
            {"credentials": credentials, "action": action, "ts": time.time()}
        )
        signature = hmac.digest(
            settings.jwt_secret.get_secret_value().encode(),
            ("exchange:" + payload).encode(),
            "sha256",
        ).hex()
        try:
            result = httpx.post(
                settings.auth_origin + "/api/identity",
                json={"payload": payload, "signature": signature},
                timeout=55,
            )
            result.raise_for_status()
            return result.json()
        except (ValueError, httpx.HTTPError):
            raise HTTPException(503, "Identity service unavailable.") from None
    message = {
        "action": action,
        "credentials": credentials,
        "baseURL": settings.neon_auth_base_url,
        "origin": settings.auth_origin,
    }
    try:
        result = subprocess.run(
            ["node", str(Path(__file__).resolve().parents[1] / "neon-session.mjs")],
            input=json.dumps(message).encode(),
            capture_output=True,
            check=True,
            timeout=55,
            env={
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")
            },
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return json.loads(result.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        raise HTTPException(503, "Neon authentication unavailable.") from None


async def authenticate(action: str, body: Credentials) -> UUID:
    """Only a confirmed SDK getSession result may create or select a local profile."""
    identity = await asyncio.to_thread(exchange, action, body)
    if "error" in identity:
        if identity["error"] == "EMAIL_NOT_VERIFIED" or (
            action == "signup" and identity["error"] == "NO_SESSION"
        ):
            raise HTTPException(
                403, "Check your email for verification before signing in."
            )
        if identity.get("status") == 429:
            raise HTTPException(429, "Try again later.")
        if identity.get("status") in (400, 401, 403, 409, 422):
            raise HTTPException(
                401 if action == "login" else 409,
                "Incorrect email or password. Check both and try again."
                if action == "login"
                else "Check your details or sign in to an existing account.",
            )
        raise HTTPException(503, "Neon authentication unavailable.")
    return await profile_id(identity)


async def profile_id(identity: dict) -> UUID:
    if identity.get("emailVerified") is not True:
        raise HTTPException(403, "Verify your email before signing in.")
    try:
        async with db() as s:
            row = await s.one(
                """INSERT INTO users(neon_id,email,name,verified_at)
                VALUES(:id,:email,:name,CASE WHEN :verified THEN now() END)
                ON CONFLICT(neon_id) DO UPDATE SET email=excluded.email,name=excluded.name,verified_at=excluded.verified_at
                RETURNING id""",
                id=identity["id"],
                email=identity["email"].lower(),
                name=identity["name"],
                verified=identity["emailVerified"],
            )
            return row["id"]
    except IntegrityError:
        raise HTTPException(409, "An existing profile needs manual linking.") from None
