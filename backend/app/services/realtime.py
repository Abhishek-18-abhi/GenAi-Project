"""Neon Realtime Live SQL capability sealing for FastAPI."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import os
import time
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_SECRET_PREFIX = "nrt_live_1"
_KEY_BYTES = 32
_SEALED_LIFETIME_SECONDS = 60
_FINGERPRINT_DOMAIN = b"neon-live-query-fingerprint-v1\0"
_JWE_HEADER = {"alg": "dir", "enc": "A256GCM", "v": 2}
_MAX_TOKEN_BYTES = 262144


@dataclass(frozen=True)
class PgParam:
    """Explicit PostgreSQL OID parameter wrapper matching @neon/realtime pgParam."""

    type_oid: int
    value: str | None

    @classmethod
    def date(cls, value: date | str) -> "PgParam":
        text = value.isoformat() if isinstance(value, date) else str(value)
        return cls(type_oid=1082, value=text[:10])


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def parse_realtime_secret(secret: str) -> bytes:
    """Decode and validate an `nrt_live_1...` Neon Realtime capability secret."""
    cleaned = secret.strip()
    if not cleaned.startswith(_SECRET_PREFIX):
        raise ValueError("Invalid Neon Realtime secret prefix")
    encoded_key = cleaned[len(_SECRET_PREFIX) :]
    padding = "=" * (-len(encoded_key) % 4)
    key = base64.urlsafe_b64decode(encoded_key + padding)
    if len(key) != _KEY_BYTES or _b64url_encode(key) != encoded_key:
        raise ValueError("Invalid Neon Realtime secret key length or encoding")
    return key


def encode_raw_parameter(value: Any) -> dict[str, Any]:
    """Encode a query parameter into the canonical Realtime parameter descriptor."""
    if isinstance(value, PgParam):
        return {
            "type_oid": value.type_oid,
            "value": None if value.value is None else _b64_encode(value.value.encode("utf-8")),
        }
    if value is None:
        return {"type_oid": 0, "value": None}
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, (str, int, float)):
        text = str(value)
    else:
        raise TypeError(f"Unsupported Realtime SQL parameter type: {type(value).__name__}")
    return {"type_oid": 0, "value": _b64_encode(text.encode("utf-8"))}


def compute_query_fingerprint(sql: str, encoded_params: list[dict[str, Any]]) -> str:
    """Compute SHA-256 fingerprint matching `@neon/realtime` queryFingerprint."""
    canonical = {"sql": sql, "parameters": encoded_params}
    payload = _FINGERPRINT_DOMAIN + json.dumps(
        canonical, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def seal_live_query(
    *,
    sql: str,
    parameters: list[Any],
    database: str,
    secret: str,
    debug_mode: bool = False,
    now_epoch_seconds: int | None = None,
) -> dict[str, Any]:
    """Encrypt and sign a read-only SQL query into a Neon Realtime SealedLiveQuery."""
    db_bytes = database.encode("utf-8")
    if not db_bytes or len(db_bytes) > 63 or "\0" in database:
        raise ValueError("Invalid Realtime database name")

    key = parse_realtime_secret(secret)
    encoded_params = [encode_raw_parameter(p) for p in parameters]
    fingerprint = compute_query_fingerprint(sql, encoded_params)

    issued_at = int(time.time()) if now_epoch_seconds is None else int(now_epoch_seconds)
    expires_at = issued_at + _SEALED_LIFETIME_SECONDS

    claims = {
        "v": 2,
        "aud": "realtime-proxy",
        "database": database,
        "error_details": "full" if debug_mode else "safe",
        "issuer": {
            "sdk": "javascript",
            "release_line": "0.2",
            "query_source": "raw_sql",
        },
        "query_fingerprint": fingerprint,
        "sql": sql,
        "parameters": encoded_params,
        "iat": issued_at,
        "exp": expires_at,
    }

    encoded_header = _b64url_encode(
        json.dumps(_JWE_HEADER, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    plaintext = json.dumps(claims, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    iv = os.urandom(12)
    encrypted = AESGCM(key).encrypt(iv, plaintext, encoded_header.encode("ascii"))
    ciphertext, tag = encrypted[:-16], encrypted[-16:]

    capability = ".".join(
        [
            encoded_header,
            "",
            _b64url_encode(iv),
            _b64url_encode(ciphertext),
            _b64url_encode(tag),
        ]
    )
    if len(capability.encode("utf-8")) > _MAX_TOKEN_BYTES:
        raise ValueError("Live-query capability exceeds the size limit")

    return {
        "capability": capability,
        "queryFingerprint": fingerprint,
        "expiresAt": expires_at * 1000,
    }
