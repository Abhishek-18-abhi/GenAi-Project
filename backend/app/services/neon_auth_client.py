"""Async Python client for Managed Neon Auth (Better Auth) endpoints."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import jwt

from app.config import Settings

logger = logging.getLogger(__name__)


def _extract_error_message(resp: httpx.Response, fallback: str) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            msg = data.get("message") or data.get("error") or data.get("detail")
            if msg:
                return str(msg)
    except Exception:
        pass
    text = resp.text.strip()
    return text or fallback


def _base_url(settings: Settings) -> str:
    url = settings.neon_auth_base_url.strip().rstrip("/")
    if not url:
        raise ValueError("NEON_AUTH_BASE_URL is not configured.")
    return url


def _headers(base: str, origin: str = "") -> dict[str, str]:
    parsed = httpx.URL(base)
    auth_origin = f"{parsed.scheme}://{parsed.host}" if parsed.host else (origin or "http://localhost:8000")
    return {
        "Origin": auth_origin,
        "Content-Type": "application/json",
    }


def _decode_unverified_claims(token: str) -> tuple[str, str]:
    payload = jwt.decode(token, options={"verify_signature": False})
    uid = str(payload.get("sub") or payload.get("id") or "")
    email = str(payload.get("email") or "")
    return uid, email


async def neon_sign_in(
    settings: Settings, email: str, password: str, origin: str
) -> tuple[str, str, str]:
    """Authenticate a Neon Auth user and retrieve their JWT bearer token."""
    base = _base_url(settings)
    hdrs = _headers(base, origin)
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            f"{base}/sign-in/email",
            headers=hdrs,
            json={"email": email.strip(), "password": password},
        )
        if res.status_code >= 400:
            raise PermissionError(_extract_error_message(res, "Invalid email or password."))

        token = res.headers.get("set-auth-jwt", "").strip()
        user_obj: dict[str, Any] = {}
        try:
            body = res.json()
            if isinstance(body, dict):
                user_obj = body.get("user") or {}
        except Exception:
            pass

        if len(token.split(".")) != 3:
            tok_res = await client.get(f"{base}/token", headers={"Origin": hdrs["Origin"]})
            if tok_res.status_code >= 400:
                raise PermissionError(
                    _extract_error_message(
                        tok_res, "Could not retrieve session token. Verify your email first."
                    )
                )
            tok_json = tok_res.json()
            token = str(tok_json.get("token") or "").strip()

        if len(token.split(".")) != 3:
            raise PermissionError("Neon Auth did not issue a valid JWT.")

        uid, claim_email = _decode_unverified_claims(token)
        final_uid = uid or str(user_obj.get("id") or "")
        final_email = claim_email or str(user_obj.get("email") or email.strip())
        return token, final_uid, final_email


async def neon_sign_up_and_send_email_otp(
    settings: Settings, email: str, password: str, origin: str
) -> None:
    """Create Neon Auth account and trigger 6-digit email verification OTP."""
    base = _base_url(settings)
    hdrs = _headers(base, origin)
    clean_email = email.strip()
    name = clean_email.split("@")[0] or "DocuMind User"
    async with httpx.AsyncClient(timeout=20.0) as client:
        sign_up_res = await client.post(
            f"{base}/sign-up/email",
            headers=hdrs,
            json={"email": clean_email, "password": password, "name": name},
        )
        if sign_up_res.status_code >= 400:
            raise ValueError(_extract_error_message(sign_up_res, "Registration failed."))

        otp_res = await client.post(
            f"{base}/email-otp/send-verification-otp",
            headers=hdrs,
            json={"email": clean_email, "type": "email-verification"},
        )
        if otp_res.status_code >= 400:
            raise ValueError(
                _extract_error_message(otp_res, "Could not send email verification code.")
            )


async def neon_verify_email_otp(
    settings: Settings, email: str, otp: str, origin: str
) -> None:
    """Verify email OTP with Neon Auth."""
    base = _base_url(settings)
    hdrs = _headers(base, origin)
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            f"{base}/email-otp/verify-email",
            headers=hdrs,
            json={"email": email.strip(), "otp": otp.strip()},
        )
        if res.status_code >= 400:
            raise PermissionError(_extract_error_message(res, "Invalid email verification code."))


async def neon_request_password_reset(
    settings: Settings, email: str, origin: str
) -> None:
    """Request a password reset OTP email from Neon Auth."""
    base = _base_url(settings)
    hdrs = _headers(base, origin)
    async with httpx.AsyncClient(timeout=20.0) as client:
        res = await client.post(
            f"{base}/email-otp/request-password-reset",
            headers=hdrs,
            json={"email": email.strip()},
        )
        if res.status_code >= 400:
            raise ValueError(_extract_error_message(res, "Could not send reset code."))


async def neon_reset_password_and_send_verify(
    settings: Settings, email: str, otp: str, new_password: str, origin: str
) -> None:
    """Apply new password via Neon Auth OTP and send final verification code."""
    base = _base_url(settings)
    hdrs = _headers(base, origin)
    clean_email = email.strip()
    async with httpx.AsyncClient(timeout=20.0) as client:
        reset_res = await client.post(
            f"{base}/email-otp/reset-password",
            headers=hdrs,
            json={"email": clean_email, "otp": otp.strip(), "password": new_password},
        )
        if reset_res.status_code >= 400:
            raise PermissionError(_extract_error_message(reset_res, "Could not reset password."))

        verify_res = await client.post(
            f"{base}/email-otp/send-verification-otp",
            headers=hdrs,
            json={"email": clean_email, "type": "email-verification"},
        )
        if verify_res.status_code >= 400:
            raise ValueError(
                _extract_error_message(
                    verify_res, "Could not send final account verification code."
                )
            )
