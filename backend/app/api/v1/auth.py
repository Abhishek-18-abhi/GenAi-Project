"""Password-based identity and revocable sessions."""

import asyncio
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException

from ...core.config import settings
from ...core.database import Repository, db
from ...core.security import CurrentUser, decode, tokens
from ...schemas.requests import Address, Credentials, Refresh, Signup, Verification
from ...services.neon_identity import authenticate, exchange

router = APIRouter(prefix="/auth")
hasher = PasswordHasher()
dummy = hasher.hash(str(uuid4()))


@router.post("/send-code")
async def send_code(body: Address) -> dict:
    """Request a managed email-verification OTP."""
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
    result = await asyncio.to_thread(exchange, "verify", body)
    if not result.get("ok"):
        raise HTTPException(
            400, "That code was invalid or expired. Request another code."
        )
    return {"ok": True}


async def issue(s: Repository, uid: UUID) -> dict:
    sid, nonce = uuid4(), uuid4()
    await s.rows(
        "INSERT INTO sessions(id,user_id,nonce,expires_at) VALUES(:sid,:uid,:nonce,now()+interval '14 days')",
        uid=uid,
        sid=sid,
        nonce=nonce,
    )
    return tokens(uid, sid, nonce)


@router.post("/signup", status_code=201)
async def signup(body: Signup) -> dict:
    if settings.neon_auth_base_url:
        try:
            uid = await authenticate("signup", body)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            return {"verification_required": True}
        async with db() as s:
            return await issue(s, uid)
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
        return await issue(s, row["id"])


@router.post("/login")
async def login(body: Credentials) -> dict:
    if settings.neon_auth_base_url:
        uid = await authenticate("login", body)
        async with db() as s:
            return await issue(s, uid)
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
        return await issue(s, row["id"])


@router.post("/refresh")
async def refresh(body: Refresh) -> dict:
    data = decode(body.refresh_token.get_secret_value(), "refresh")
    nonce = uuid4()
    async with db() as s:
        row = await s.one(
            """UPDATE sessions SET nonce=:new,updated_at=now(),expires_at=now()+interval '14 days'
            WHERE id=:sid AND user_id=:uid AND nonce=:nonce AND expires_at>now() RETURNING id""",
            new=nonce,
            **data,
        )
        if not row:
            raise HTTPException(401, "Session expired.")
        return tokens(data["uid"], data["sid"], nonce)


@router.get("/me")
async def profile(u: CurrentUser) -> dict:
    return {k: v for k, v in u.items() if k != "sid"}


@router.post("/logout")
async def logout(u: CurrentUser) -> dict:
    async with db() as s:
        await s.rows(
            "DELETE FROM sessions WHERE user_id=:uid AND id=:sid",
            uid=u["id"],
            sid=u["sid"],
        )
    return {"ok": True}
