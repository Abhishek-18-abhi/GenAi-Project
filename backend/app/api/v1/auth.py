"""Password-based identity and revocable sessions."""

import asyncio
import logging
import secrets
import time
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from ...core.config import settings
from ...core.database import Repository, db
from ...core.security import CurrentUser, decode, tokens
from ...schemas.requests import (
    Address,
    Credentials,
    PasswordReset,
    Refresh,
    Signup,
    Verification,
)
from ...services.billing_service import release_unlinked
from ...services.limits import limit
from ...services.neon_identity import authenticate, exchange, profile_id
from ...services.storage import storage
from .security import _ip_hint, _log_security_event, _ua_hint

router = APIRouter(prefix="/auth")
hasher = PasswordHasher()
dummy = hasher.hash(str(uuid4()))


@router.post("/send-code")
async def send_code(body: Address) -> dict:
    """Request a managed email-verification OTP."""
    await limit("otp-send", body.email.lower(), 1)
    result = await asyncio.to_thread(exchange, "send", body)
    if not result.get("ok"):
        raise HTTPException(
            429 if result.get("status") == 429 else 400,
            "Unable to request a code. Check your email or retry in a minute.",
        )
    return {"ok": True}


@router.post("/verify-email")
async def verify_email(body: Verification) -> dict:
    """Verify with Neon. The normal sign-in flow issues application tokens."""
    await limit("otp-attempt", body.email.lower(), 5)
    result = await asyncio.to_thread(exchange, "verify", body)
    if not result.get("ok"):
        raise HTTPException(
            400, "That code was invalid or expired. Request another code."
        )
    return {"ok": True}


def request_reset_code(body: Address) -> None:
    try:
        result = exchange("forgot-password", body)
    except HTTPException:
        result = {}
    if result.get("ok") is not True:
        logging.getLogger(__name__).warning("Password reset code request failed.")


@router.post("/forgot-password")
async def forgot_password(body: Address) -> dict:
    """Finish the provider request before the serverless invocation ends."""
    if not settings.neon_auth_base_url:
        raise HTTPException(503, "Password reset is unavailable.")
    await limit("reset-send", body.email.lower(), 1)
    await asyncio.to_thread(request_reset_code, body)
    return {"ok": True}


@router.post("/reset-password")
async def reset_password(body: PasswordReset) -> dict:
    """Revoke active sessions only after Neon has consumed the reset code."""
    if not settings.neon_auth_base_url:
        raise HTTPException(503, "Password reset is unavailable.")
    email = body.email.lower()
    await limit("reset-attempt", email, 5)
    result = await asyncio.to_thread(exchange, "reset-password", body)
    if result.get("ok") is not True:
        if result.get("status") == 429:
            raise HTTPException(429, "Too many attempts. Try again later.")
        if result.get("status") not in (400, 401, 403, 409, 422):
            raise HTTPException(503, "Password reset is unavailable.")
        raise HTTPException(
            400, "That code was invalid or expired. Request another code."
        )
    async with db() as s:
        account = await s.one(
            """SELECT id FROM users WHERE neon_id IS NOT NULL
               AND lower(email)=:email FOR UPDATE""", email=email,
        )
        if account:
            uid = account["id"]
            await s.rows("DELETE FROM sessions WHERE user_id=:uid", uid=uid)
            await s.rows("SELECT set_config('documind.uid', :actor, true)", actor=str(uid))
            await _log_security_event(
                s, uid, "password.reset", "Your password was reset and all devices were signed out.",
                notice="Password reset",
            )
    return {"ok": True}


COOKIE = "dm_refresh"
PATH = "/api/v1/auth"


def deliver(request, response, uid, sid, nonce):
    pair = tokens(uid, sid, nonce)
    if request.headers.get("x-documind-client") == "browser":
        response.set_cookie(
            COOKIE,
            pair.pop("refresh_token"),
            max_age=14 * 86400,
            path=PATH,
            httponly=True,
            secure=True,
            samesite="strict",
        )
        pair["session_id"] = str(sid)
    return pair


async def issue(s: Repository, uid: UUID, request: Request, response: Response) -> dict:
    sid, nonce = uuid4(), uuid4()
    device, network = _ua_hint(request), _ip_hint(request)
    # Serialize sign-in with the administrator's suspension and session revocation.
    session = await s.one(
        """INSERT INTO sessions(id,user_id,nonce,expires_at,user_agent,ip_hint,label,last_used_at)
           SELECT :sid,id,:nonce,now()+interval '14 days',:device,:network,:device,now()
           FROM users WHERE id=:uid AND NOT suspended FOR UPDATE
           RETURNING id""",
        uid=uid,
        sid=sid,
        nonce=nonce, device=device, network=network,
    )
    if not session:
        raise HTTPException(403, "Account access is disabled. Contact support.")
    # The notice and event belong to the verified account and commit with the session.
    await s.rows("SELECT set_config('documind.uid', :actor, true)", actor=str(uid))
    recent = await s.rows(
        """SELECT user_agent,ip_hint FROM public.user_security_events
           WHERE user_id=:uid AND event_type IN ('login.success','login.unfamiliar')
             AND created_at > now()-interval '30 days'
           ORDER BY created_at DESC LIMIT 20""",
        uid=uid,
    )
    unfamiliar = bool(recent) and not any(
        event["user_agent"] == device and event["ip_hint"] == network for event in recent
    )
    await _log_security_event(
        s, uid, "login.unfamiliar" if unfamiliar else "login.success",
        f"Signed in using {device}. If this wasn't you, revoke the session and reset your password.",
        request=request, notice="Unfamiliar device or network" if unfamiliar else "New sign-in",
    )
    return deliver(request, response, uid, sid, nonce)


@router.post("/signup", status_code=201)
async def signup(body: Signup, request: Request, response: Response) -> dict:
    await limit("credentials", body.email.lower(), 8)
    if settings.neon_auth_base_url:
        try:
            uid = await authenticate("signup", body)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            return {"verification_required": True}
        async with db() as s:
            return await issue(s, uid, request, response)
    hashed = await asyncio.to_thread(hasher.hash, body.password.get_secret_value())
    async with db() as s:
        row = await s.one(
            """INSERT INTO users(email,name,password_hash) VALUES(:email,:name,:hashed)
            ON CONFLICT DO NOTHING RETURNING id""",
            email=body.email.lower(),
            name=body.name.strip(),
            hashed=hashed,
        )
        if not row:
            raise HTTPException(409, "Email already registered.")
        return await issue(s, row["id"], request, response)


@router.post("/login")
async def login(body: Credentials, request: Request, response: Response) -> dict:
    await limit("credentials", body.email.lower(), 8)
    if settings.neon_auth_base_url:
        uid = await authenticate("login", body)
        async with db() as s:
            return await issue(s, uid, request, response)
    async with db() as s:
        row = await s.one(
            "SELECT id,password_hash FROM users WHERE neon_id IS NULL AND lower(email)=:email",
            email=body.email.lower(),
        )
    try:
        await asyncio.to_thread(
            hasher.verify,
            row.get("password_hash", dummy),
            body.password.get_secret_value(),
        )
    except VerificationError:
        raise HTTPException(401, "Incorrect email or password.") from None
    async with db() as s:
        return await issue(s, row["id"], request, response)


@router.post("/refresh")
async def refresh(
    request: Request, response: Response, body: Refresh | None = None
) -> dict:
    if body:
        data = decode(body.refresh_token.get_secret_value(), "refresh")
    else:
        data = decode(request.cookies.get(COOKIE, ""), "refresh")
        if request.headers.get("x-documind-client") != "browser" or request.headers.get(
            "x-session-id"
        ) != str(data["sid"]):
            raise HTTPException(401, "Please sign in again.")
    nonce = uuid4()
    async with db() as s:
        row = await s.one(
            """UPDATE sessions SET nonce=:new,updated_at=now(),expires_at=now()+interval '14 days'
            WHERE id=:sid AND user_id=:uid AND nonce=:nonce AND expires_at>now()
            AND dm_session_ok(user_id,created_at) AND EXISTS
            (SELECT FROM users WHERE users.id=:uid AND NOT suspended
             AND (users.role<>'admin' OR coalesce(sessions.last_used_at,sessions.created_at)
                  >= now() - interval '30 minutes')
             AND (NOT :managed OR neon_id IS NOT NULL)) RETURNING id""",
            new=nonce,
            managed=bool(settings.neon_auth_base_url),
            **data,
        )
        if not row:
            raise HTTPException(401, "Session expired.")
        return deliver(request, response, data["uid"], data["sid"], nonce)


@router.get("/me")
async def profile(u: CurrentUser) -> dict:
    data = {k: v for k, v in u.items() if k != "sid"}
    if "preferences" not in data or "avatar_data" not in data:
        async with db(u["id"]) as s:
            extra = await s.one(
                "SELECT preferences, avatar_data FROM users WHERE id=:uid",
                uid=u["id"],
            )
        data.setdefault("preferences", extra.get("preferences") or {})
        data.setdefault("avatar_data", extra.get("avatar_data"))
    if data.get("role") == "admin":
        # The authenticated dependency already read the current administrator rank.
        data["admin_role"] = data.get("admin_role") or "owner"
    return data


@router.post("/logout")
async def logout(u: CurrentUser, response: Response) -> dict:
    response.delete_cookie(
        COOKIE, path=PATH, secure=True, httponly=True, samesite="strict"
    )
    async with db() as s:
        await s.rows(
            "DELETE FROM sessions WHERE user_id=:uid AND id=:sid",
            uid=u["id"],
            sid=u["sid"],
        )
    return {"ok": True}


class GoogleProof(BaseModel):
    state: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")
    verifier: SecretStr = Field(min_length=8, max_length=4096)


@router.get("/google")
async def google_config():
    return {
        "enabled": bool(
            settings.neon_auth_base_url and settings.auth_origin.startswith("https://")
        )
    }


def oauth_cookie(state, challenge):
    return jwt.encode(
        {
            "state": state,
            "challenge": challenge,
            "aud": "dm-google",
            "exp": int(time.time()) + 600,
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


@router.post("/google/start")
async def google_start(response: Response):
    if not (await google_config())["enabled"]:
        raise HTTPException(404, "Google sign-in unavailable.")
    state = secrets.token_urlsafe(32)
    result = await asyncio.to_thread(exchange, "google-start", {"state": state})
    target = urlsplit(result.get("url", ""))
    trusted = urlsplit(settings.neon_auth_base_url)
    if target.scheme != "https" or target.netloc not in (
        trusted.netloc,
        "accounts.google.com",
    ):
        raise HTTPException(503, "Google sign-in unavailable. Try email login.")
    cookie = oauth_cookie(state, result.get("challenge"))
    if not result.get("challenge") or len(cookie) > 3800:
        raise HTTPException(503, "Google sign-in could not start. Try email login.")
    response.set_cookie(
        "dm_oauth",
        cookie,
        max_age=600,
        httponly=True,
        secure=True,
        samesite="lax",
        path=PATH,
    )
    return {"url": result["url"], "state": state}


async def google_identity(proof: GoogleProof, request: Request, response: Response):
    cookie = request.cookies.get("dm_oauth", "")
    try:
        binding = jwt.decode(
            cookie,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            audience="dm-google",
            options={"require": ["exp", "state", "challenge"]},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(403, "Restart Google sign-in in this tab.") from None
    if not settings.neon_auth_base_url or not secrets.compare_digest(
        proof.state.encode(), binding["state"].encode()
    ):
        raise HTTPException(403, "Restart Google sign-in in this tab.")
    result = await asyncio.to_thread(
        exchange,
        "google-finish",
        {
            "verifier": proof.verifier.get_secret_value(),
            "challenge": binding["challenge"],
        },
    )
    if (
        not result.get("id")
        or not result.get("email")
        or result.get("emailVerified") is not True
    ):
        raise HTTPException(403, "Google verification failed. Start again.")
    response.delete_cookie(
        "dm_oauth", path=PATH, secure=True, httponly=True, samesite="lax"
    )
    return result


@router.post("/google/finish")
async def google_finish(body: GoogleProof, request: Request, response: Response):
    identity = await google_identity(body, request, response)
    uid = await profile_id(identity)
    async with db() as s:
        return await issue(s, uid, request, response)


class Erasure(BaseModel):
    confirmation: Literal["DELETE"]
    password: SecretStr | None = Field(default=None, min_length=8, max_length=128)
    google: GoogleProof | None = None


@router.post("/delete-account")
async def erase(
    body: Erasure, u: CurrentUser, request: Request, response: Response
) -> dict:
    uid = u["id"]
    await limit("erase", str(uid), 4)
    async with db() as s:
        account = await s.one("SELECT neon_id FROM users WHERE id=:uid", uid=uid)
        if account and account["neon_id"] is None and not settings.neon_auth_base_url:
            account.update(
                await s.one(
                    "SELECT password_hash FROM users WHERE id=:uid AND neon_id IS NULL",
                    uid=uid,
                )
            )
    if not account or not (account.get("neon_id") or account.get("password_hash")):
        raise HTTPException(401, "Session expired.")
    subject = account["neon_id"]
    if body.google and subject:
        proof = await google_identity(body.google, request, response)
        if proof["id"] != subject or proof["email"].lower() != u["email"].lower():
            raise HTTPException(403, "Confirm with the same Google account.")
    elif not body.password:
        raise HTTPException(422, "Confirm your current password or Google account.")
    elif subject:
        identity = await asyncio.to_thread(
            exchange, "login", Credentials(email=u["email"], password=body.password)
        )
        if identity.get("status") in (429, 503):
            raise HTTPException(
                identity["status"], "Unable to confirm identity. Try again later."
            )
        if (
            identity.get("id") != subject
            or identity.get("emailVerified") is not True
            or identity.get("email", "").lower() != u["email"].lower()
        ):
            raise HTTPException(403, "Unable to confirm your password.")
    else:
        try:
            await asyncio.to_thread(
                hasher.verify,
                account["password_hash"],
                body.password.get_secret_value(),
            )
        except VerificationError:
            raise HTTPException(403, "Unable to confirm your password.") from None
    async with db() as s:
        await s.one("SELECT id FROM users WHERE id=:uid FOR UPDATE", uid=uid)
        await release_unlinked(s, uid)
        docs = await s.rows("SELECT id FROM documents WHERE user_id=:uid", uid=uid)
        result = await s.one(
            "SELECT dm_erase(:uid,:sid,:subject) AS status",
            uid=uid,
            sid=u["sid"],
            subject=subject,
        )
        if result["status"] == "subscription":
            raise HTTPException(
                409,
                "Cancel your checkout or subscription under Plan before deleting your account.",
            )
        if result["status"] != "deleted":
            raise HTTPException(401, "Session expired.")
        for doc in docs:
            await asyncio.to_thread(storage.delete, doc["id"])
    response.delete_cookie(
        COOKIE, path=PATH, secure=True, httponly=True, samesite="strict"
    )
    return {"ok": True}
