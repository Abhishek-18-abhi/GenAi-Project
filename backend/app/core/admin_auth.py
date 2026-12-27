"""Admin RBAC, step-up authentication, stdlib RFC 6238 TOTP, and audit helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Request

from .config import settings

ADMIN_ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "support": 2,
    "admin": 3,
    "owner": 4,
}

ADMIN_ROLES: tuple[str, ...] = tuple(ADMIN_ROLE_RANK.keys())
STEP_UP_TTL_SECONDS = 600
ADMIN_IDLE_TIMEOUT_SECONDS = 1800

_REDACTED_AUDIT_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "mfa_secret",
        "admin_mfa_secret_enc",
        "recovery_codes",
        "admin_mfa_recovery_hashes",
        "nonce",
        "content",
        "text",
        "document_text",
        "message_text",
        "raw_text",
        "chunk",
        "chunks",
        "filename",
        "file_name",
        "title",
        "chat_title",
        "summary",
        "summaries",
        "embedding",
        "embeddings",
        "annotation",
        "annotations",
        "bookmark",
        "bookmarks",
        "folder_name",
        "workspace_name",
        "citation",
        "study_note",
        "extract",
        "compare",
        "answer",
        "question",
        "page_text",
        "document_pages",
    }
)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def effective_admin_role(u: dict | None) -> str | None:
    """Return effective admin role, or None if user is not a platform admin."""
    if not u or u.get("role") != "admin":
        return None
    raw = u.get("admin_role")
    if raw is None or raw == "":
        # Safe compatibility for legacy admin rows without admin_role populated yet.
        return "owner"
    if isinstance(raw, str) and raw in ADMIN_ROLE_RANK:
        return raw
    return None


def require_admin_role(
    u: dict | None,
    min_role: str = "viewer",
    *,
    now: datetime | None = None,
) -> str:
    """Validate admin auth, minimum role rank, and 30-minute idle timeout."""
    if min_role not in ADMIN_ROLE_RANK:
        raise ValueError(f"Unknown admin role: {min_role}")
    if not u:
        raise HTTPException(401, "Authentication required.")
    role = effective_admin_role(u)
    if role is None:
        raise HTTPException(403, "Administrator access required.")
    last_active = _as_utc(u.get("last_active_at"))
    if last_active is not None:
        current = _as_utc(now) or datetime.now(UTC)
        if (current - last_active).total_seconds() > ADMIN_IDLE_TIMEOUT_SECONDS:
            raise HTTPException(401, "Admin session timed out due to inactivity.")
    if ADMIN_ROLE_RANK[role] < ADMIN_ROLE_RANK[min_role]:
        raise HTTPException(
            403, f"Requires {min_role} administrator role or higher."
        )
    return role


def require_step_up(
    u: dict | None,
    session_step_up_at: datetime | None = None,
    *,
    now: datetime | None = None,
) -> None:
    """Require recent admin re-authentication within STEP_UP_TTL_SECONDS."""
    require_admin_role(u, "viewer", now=now)
    step_up = _as_utc(session_step_up_at)
    current = _as_utc(now) or datetime.now(UTC)
    if step_up is None or (current - step_up).total_seconds() > STEP_UP_TTL_SECONDS:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "step_up_required",
                "message": "Re-authentication required within the last 10 minutes.",
            },
        )


def _derive_key(purpose: bytes) -> bytes:
    secret = settings.jwt_secret.get_secret_value().encode("utf-8")
    return hmac.new(secret, purpose, hashlib.sha256).digest()


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hmac.new(
            key, nonce + struct.pack(">I", counter), hashlib.sha256
        ).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_secret(secret: str) -> str:
    """Encrypt a TOTP secret using an HMAC-authenticated stream envelope."""
    enc_key = _derive_key(b"documind:admin_mfa:enc")
    mac_key = _derive_key(b"documind:admin_mfa:mac")
    nonce = secrets.token_bytes(16)
    plaintext = secret.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream))
    tag = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    blob = nonce + ciphertext + tag
    return "v1:" + base64.urlsafe_b64encode(blob).decode("ascii")


def decrypt_secret(enc: str) -> str:
    """Decrypt and authenticate an encrypted TOTP secret envelope."""
    if not enc or not enc.startswith("v1:"):
        raise ValueError("Invalid encrypted secret format.")
    blob = base64.urlsafe_b64decode(enc[3:].encode("ascii"))
    if len(blob) < 48:
        raise ValueError("Encrypted secret payload is truncated.")
    nonce = blob[:16]
    ciphertext = blob[16:-32]
    tag = blob[-32:]
    mac_key = _derive_key(b"documind:admin_mfa:mac")
    expected_tag = hmac.new(
        mac_key, b"v1" + nonce + ciphertext, hashlib.sha256
    ).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Encrypted secret authentication failed.")
    enc_key = _derive_key(b"documind:admin_mfa:enc")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    return plaintext.decode("utf-8")


def generate_totp_secret() -> str:
    """Generate a 160-bit Base32 secret (no padding) per RFC 6238."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def totp_uri(secret: str, email: str, issuer: str = "DocuMind AI") -> str:
    """Build an otpauth:// URI compatible with authenticator apps."""
    label = quote(f"{issuer}:{email}", safe=":")
    return (
        f"otpauth://totp/{label}?secret={quote(secret)}"
        f"&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
    )


def _decode_b32(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    pad = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad), casefold=True)


def generate_totp_code(
    secret: str,
    *,
    now: float | None = None,
    period: int = 30,
    digits: int = 6,
) -> str:
    """Compute the current RFC 6238 TOTP code."""
    key = _decode_b32(secret)
    counter = int((time.time() if now is None else now) // period)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


def verify_totp(
    secret: str,
    code: str,
    *,
    window: int = 1,
    now: float | None = None,
    period: int = 30,
) -> bool:
    """Verify a 6-digit RFC 6238 TOTP code within +/- window steps."""
    if not secret or not isinstance(code, str):
        return False
    candidate = code.strip().replace(" ", "")
    if len(candidate) != 6 or not candidate.isdigit():
        return False
    ts = time.time() if now is None else now
    matched = False
    for step in range(-window, window + 1):
        expected = generate_totp_code(secret, now=ts + (step * period), period=period)
        if hmac.compare_digest(candidate, expected):
            matched = True
    return matched


def generate_recovery_codes(count: int = 8) -> list[str]:
    """Generate single-use admin MFA recovery codes."""
    codes: list[str] = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        codes.append(f"{raw[:4]}-{raw[4:]}")
    return codes


def hash_recovery_code(code: str) -> str:
    """Hash a normalized recovery code with an HMAC-SHA256 key."""
    normalized = code.strip().replace("-", "").replace(" ", "").upper()
    key = _derive_key(b"documind:admin_mfa:recovery")
    return hmac.new(key, normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_and_consume_recovery_code(
    hashes: list[str] | None, code: str
) -> tuple[bool, list[str]]:
    """Verify a recovery code once and return (matched, remaining_hashes)."""
    if not hashes or not isinstance(code, str) or not code.strip():
        return False, list(hashes or [])
    candidate_hash = hash_recovery_code(code)
    remaining: list[str] = []
    matched = False
    for stored in hashes:
        if not matched and isinstance(stored, str) and hmac.compare_digest(
            stored, candidate_hash
        ):
            matched = True
            continue
        remaining.append(stored)
    return matched, remaining


def mask_email_hint(email: str | None) -> str:
    """Return a masked email suitable for admin lists and metadata search."""
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    prefix = local[:1] if local else "*"
    return f"{prefix}***@{domain}"


def sanitize_audit_state(data: Any) -> Any:
    """Strip secrets, tokens, and document/chat text from audit payloads."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for k, v in data.items():
            key = str(k).lower()
            if key in _REDACTED_AUDIT_KEYS:
                continue
            cleaned[k] = sanitize_audit_state(v)
        return cleaned
    if isinstance(data, list):
        return [sanitize_audit_state(item) for item in data]
    return data


def _ip_hint(request: Request | None) -> str | None:
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for", "")
    raw = forwarded.split(",")[0].strip() if forwarded else ""
    if not raw and getattr(request, "client", None):
        raw = getattr(request.client, "host", "") or ""
    if not raw:
        return None
    if ":" in raw:
        parts = raw.split(":")
        return ":".join(parts[:2]) + ":*"
    octets = raw.split(".")
    if len(octets) == 4:
        return ".".join(octets[:3]) + ".*"
    return raw[:64]


def _ua_hint(request: Request | None) -> str | None:
    if request is None:
        return None
    ua = request.headers.get("user-agent", "").strip()
    return ua[:200] if ua else None


async def write_admin_audit(
    conn_or_session: Any,
    u: dict,
    request: Request | None,
    action: str,
    *,
    target_id: str | None = None,
    before_state: dict | None = None,
    after_state: dict | None = None,
    reason: str | None = None,
    result: str = "completed",
    details: dict | None = None,
) -> None:
    """Insert a sanitized append-only audit log entry."""
    safe_before = sanitize_audit_state(before_state) if before_state is not None else None
    safe_after = sanitize_audit_state(after_state) if after_state is not None else None
    safe_details = sanitize_audit_state(details or {})
    request_id = (
        getattr(getattr(request, "state", None), "request_id", None)
        if request is not None
        else None
    )
    await conn_or_session.rows(
        """INSERT INTO public.audit_logs(
            user_id, action, actor_role, ip_hint, user_agent, request_id,
            target_id, before_state, after_state, reason, result, details
        ) VALUES (
            :uid, :action, :actor_role, :ip_hint, :user_agent, :request_id,
            :target_id, CAST(:before_state AS jsonb), CAST(:after_state AS jsonb),
            :reason, :result, CAST(:details AS jsonb)
        )""",
        uid=u.get("id"),
        action=action,
        actor_role=effective_admin_role(u),
        ip_hint=_ip_hint(request),
        user_agent=_ua_hint(request),
        request_id=request_id,
        target_id=str(target_id) if target_id is not None else None,
        before_state=json.dumps(safe_before, default=str)
        if safe_before is not None
        else None,
        after_state=json.dumps(safe_after, default=str)
        if safe_after is not None
        else None,
        reason=reason,
        result=result,
        details=json.dumps(safe_details, default=str),
    )
