"""User authentication, verification challenges, OTP state, and account lifecycle repository."""

import asyncio
from datetime import datetime, timedelta, UTC
import hmac
import time
from typing import Any, Literal
import uuid

import jwt

from app.services.repositories.base import _AuthHelperMixin, _DialectMixin, _utc_now_iso


class SharedUsersRepoMixin(_AuthHelperMixin, _DialectMixin):
    """Shared user & OTP challenge repository for SQLite and Neon Postgres."""

    _jwks_client: Any = None

    def _run_ensure_schema(self) -> None:
        if hasattr(self, "ensure_schema"):
            self.ensure_schema()  # type: ignore[attr-defined]

    async def verify_user(
        self, bearer_token: str | None
    ) -> tuple[str, str, str, Literal["neon_auth", "local_auth"]]:
        if not bearer_token:
            raise PermissionError("Authentication required. Please sign in or register.")

        if self._jwks_client is not None:
            def _verify_neon_jwt() -> tuple[str, str, str]:
                signing_key = self._jwks_client.get_signing_key_from_jwt(bearer_token)
                payload = jwt.decode(
                    bearer_token,
                    signing_key.key,
                    algorithms=["EdDSA", "RS256", "ES256"],
                    options={"verify_aud": False},
                )
                uid = str(payload.get("sub") or payload.get("id") or "")
                email = str(payload.get("email") or "user@documind.app")
                phone = str(payload.get("phone") or payload.get("phoneNumber") or "")
                if not uid:
                    raise PermissionError("Invalid Neon Auth token.")
                return uid, email, phone

            try:
                uid, email, phone = await asyncio.to_thread(_verify_neon_jwt)
                return uid, email, phone, "neon_auth"
            except Exception as exc:
                raise PermissionError(f"Invalid or expired Neon session token: {exc}") from exc

        uid, _email = self._decode_token(bearer_token)
        ph = self._ph
        tbl = self._users_table

        def _fetch_user() -> dict | None:
            self._run_ensure_schema()
            with self._connect() as conn:  # type: ignore[attr-defined]
                return conn.execute(
                    f"SELECT id, email, phone, email_verified, phone_verified FROM {tbl} WHERE id = {ph}",
                    (uid,),
                ).fetchone()

        row = await self._run_db(_fetch_user)
        if not row or not row["email_verified"] or not row["phone_verified"]:
            raise PermissionError("Account not found or verification incomplete.")
        return uid, str(row["email"]), str(row["phone"] or ""), "local_auth"

    def create_registration_challenge(
        self, email: str, phone: str, password: str
    ) -> tuple[str, str, str]:
        self._run_ensure_schema()
        norm_email = email.strip().lower()
        ph = self._ph
        users_tbl = self._users_table
        chal_tbl = self._t("verification_challenges")

        with self._connect_rw() as conn:
            existing = conn.execute(
                f"SELECT id FROM {users_tbl} WHERE email = {ph}", (norm_email,)
            ).fetchone()
            if existing:
                raise ValueError("An account with this email is already registered.")
            conn.execute(
                f"DELETE FROM {chal_tbl} WHERE email = {ph} AND purpose = 'register'",
                (norm_email,),
            )
            challenge_id = str(uuid.uuid4())
            email_code = self._generate_otp()
            phone_code = self._generate_otp()
            expires_at = int((datetime.now(UTC) + timedelta(minutes=10)).timestamp())
            conn.execute(
                f"""
                INSERT INTO {chal_tbl} (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts, created_at
                ) VALUES ({ph}, 'register', {ph}, {ph}, {ph}, {ph}, {ph}, {ph}, 0, {ph})
                """,
                (
                    challenge_id,
                    norm_email,
                    phone,
                    self._hash_otp(email_code),
                    self._hash_otp(phone_code),
                    self._hash_password(password),
                    expires_at,
                    _utc_now_iso(),
                ),
            )
        return challenge_id, email_code, phone_code

    def complete_registration(
        self, challenge_id: str, email_code: str, phone_code: str
    ) -> tuple[str, str, str, str]:
        self._run_ensure_schema()
        now_ts = int(datetime.now(UTC).timestamp())
        ph = self._ph
        users_tbl = self._users_table
        chal_tbl = self._t("verification_challenges")

        with self._connect_rw() as conn:
            row = conn.execute(
                f"SELECT * FROM {chal_tbl} WHERE id = {ph} AND purpose = 'register'",
                (challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired registration session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                raise PermissionError("Verification codes expired. Please register again.")
            if int(row["attempts"]) >= 5:
                conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                raise PermissionError("Too many failed attempts. Please register again.")

            email_ok = hmac.compare_digest(self._hash_otp(email_code), row["email_code_hash"])
            is_email_fallback = row["phone_code_hash"] == "__EMAIL_FALLBACK__"
            phone_ok = True if is_email_fallback else hmac.compare_digest(
                self._hash_otp(phone_code), row["phone_code_hash"]
            )
            if not email_ok or not phone_ok:
                conn.execute(
                    f"UPDATE {chal_tbl} SET attempts = attempts + 1 WHERE id = {ph}",
                    (challenge_id,),
                )
                if not email_ok and not phone_ok:
                    raise PermissionError("Both Email and Phone OTP codes are incorrect.")
                if not email_ok:
                    raise PermissionError("Email verification code is incorrect.")
                raise PermissionError("Phone OTP code is incorrect.")

            user_id = str(uuid.uuid4())
            phone_verified_val: Any = (
                False if (is_email_fallback and self._bool_false == "false")
                else (True if (not is_email_fallback and self._bool_true == "true") else (0 if is_email_fallback else 1))
            )
            email_verified_val: Any = True if self._bool_true == "true" else 1
            conn.execute(
                f"""
                INSERT INTO {users_tbl} (
                    id, email, phone, password_hash, email_verified, phone_verified, created_at
                ) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})
                """,
                (
                    user_id,
                    row["email"],
                    row["phone"],
                    row["pending_password_hash"],
                    email_verified_val,
                    phone_verified_val,
                    _utc_now_iso(),
                ),
            )
            conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
        return self._issue_token(user_id, row["email"]), user_id, str(row["email"]), str(row["phone"])

    def allow_email_fallback_for_registration(self, challenge_id: str) -> None:
        self._run_ensure_schema()
        ph = self._ph
        chal_tbl = self._t("verification_challenges")
        with self._connect_rw() as conn:
            conn.execute(
                f"UPDATE {chal_tbl} SET phone_code_hash = '__EMAIL_FALLBACK__' WHERE id = {ph} AND purpose = 'register'",
                (challenge_id,),
            )

    def authenticate_local_user(self, email: str, password: str) -> tuple[str, str, str, str]:
        self._run_ensure_schema()
        norm_email = email.strip().lower()
        ph = self._ph
        users_tbl = self._users_table
        with self._connect_rw() as conn:
            row = conn.execute(
                f"SELECT id, email, phone, password_hash FROM {users_tbl} WHERE email = {ph}",
                (norm_email,),
            ).fetchone()
            if not row or not self._verify_password(password, row["password_hash"]):
                raise PermissionError("Invalid email or password.")
            if self._needs_password_rehash(row["password_hash"]):
                upgraded = self._hash_password(password)
                conn.execute(
                    f"UPDATE {users_tbl} SET password_hash = {ph} WHERE id = {ph}",
                    (upgraded, row["id"]),
                )
        return (
            self._issue_token(row["id"], row["email"]),
            str(row["id"]),
            str(row["email"]),
            str(row["phone"] or ""),
        )

    def create_password_reset_challenge(self, email: str) -> tuple[str, str, str]:
        self._run_ensure_schema()
        norm_email = email.strip().lower()
        ph = self._ph
        users_tbl = self._users_table
        chal_tbl = self._t("verification_challenges")
        with self._connect_rw() as conn:
            user_row = conn.execute(
                f"SELECT id, email FROM {users_tbl} WHERE email = {ph}", (norm_email,)
            ).fetchone()
            if not user_row:
                raise LookupError("No registered account found with this email address.")
            conn.execute(
                f"DELETE FROM {chal_tbl} WHERE email = {ph} AND purpose IN ('reset_request', 'reset_verify')",
                (norm_email,),
            )
            challenge_id = str(uuid.uuid4())
            code = self._generate_otp()
            expires_at = int((datetime.now(UTC) + timedelta(minutes=10)).timestamp())
            conn.execute(
                f"""
                INSERT INTO {chal_tbl} (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts, created_at
                ) VALUES ({ph}, 'reset_request', {ph}, '', {ph}, '', '', {ph}, 0, {ph})
                """,
                (challenge_id, norm_email, self._hash_otp(code), expires_at, _utc_now_iso()),
            )
        return challenge_id, norm_email, code

    def stage_new_password_with_email_verification(
        self, challenge_id: str, reset_code: str, new_password: str
    ) -> tuple[str, str, str]:
        self._run_ensure_schema()
        now_ts = int(datetime.now(UTC).timestamp())
        ph = self._ph
        chal_tbl = self._t("verification_challenges")
        with self._connect_rw() as conn:
            row = conn.execute(
                f"SELECT * FROM {chal_tbl} WHERE id = {ph} AND purpose = 'reset_request'",
                (challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired password reset session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                raise PermissionError("Reset code expired. Please request a new reset.")
            if int(row["attempts"]) >= 5:
                conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                raise PermissionError("Too many failed attempts. Please start again.")
            if not hmac.compare_digest(self._hash_otp(reset_code), row["email_code_hash"]):
                conn.execute(
                    f"UPDATE {chal_tbl} SET attempts = attempts + 1 WHERE id = {ph}",
                    (challenge_id,),
                )
                raise PermissionError("Reset code sent to your email is incorrect.")

            verify_id = str(uuid.uuid4())
            verify_code = self._generate_otp()
            expires_at = int((datetime.now(UTC) + timedelta(minutes=10)).timestamp())
            conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
            conn.execute(
                f"""
                INSERT INTO {chal_tbl} (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts, created_at
                ) VALUES ({ph}, 'reset_verify', {ph}, '', {ph}, '', {ph}, {ph}, 0, {ph})
                """,
                (
                    verify_id,
                    row["email"],
                    self._hash_otp(verify_code),
                    self._hash_password(new_password),
                    expires_at,
                    _utc_now_iso(),
                ),
            )
        return verify_id, str(row["email"]), verify_code

    def confirm_password_reset_verification(
        self, verify_challenge_id: str, verification_code: str
    ) -> str:
        self._run_ensure_schema()
        now_ts = int(datetime.now(UTC).timestamp())
        ph = self._ph
        users_tbl = self._users_table
        chal_tbl = self._t("verification_challenges")
        with self._connect_rw() as conn:
            row = conn.execute(
                f"SELECT * FROM {chal_tbl} WHERE id = {ph} AND purpose = 'reset_verify'",
                (verify_challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired verification session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (verify_challenge_id,))
                raise PermissionError("Verification code expired. Please restart password reset.")
            if int(row["attempts"]) >= 5:
                conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (verify_challenge_id,))
                raise PermissionError("Too many failed attempts.")
            if not hmac.compare_digest(self._hash_otp(verification_code), row["email_code_hash"]):
                conn.execute(
                    f"UPDATE {chal_tbl} SET attempts = attempts + 1 WHERE id = {ph}",
                    (verify_challenge_id,),
                )
                raise PermissionError("Email verification code is incorrect.")

            conn.execute(
                f"UPDATE {users_tbl} SET password_hash = {ph} WHERE email = {ph}",
                (row["pending_password_hash"], row["email"]),
            )
            conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (verify_challenge_id,))
        return str(row["email"])

    async def create_phone_otp_challenge(
        self, phone: str, provider: str, code: str = "", ttl_seconds: int = 600
    ) -> str:
        ph = self._ph
        chal_tbl = self._t("verification_challenges")

        def _create() -> str:
            self._run_ensure_schema()
            challenge_id = str(uuid.uuid4())
            expires_at = int(time.time()) + ttl_seconds
            code_hash = self._hash_otp(code) if code else ""
            with self._connect_rw() as conn:
                conn.execute(
                    f"DELETE FROM {chal_tbl} WHERE phone = {ph} AND purpose = 'phone_otp'",
                    (phone,),
                )
                conn.execute(
                    f"""
                    INSERT INTO {chal_tbl} (
                        id, purpose, email, phone, email_code_hash, phone_code_hash,
                        pending_password_hash, expires_at, attempts, created_at
                    ) VALUES ({ph}, 'phone_otp', '', {ph}, {ph}, {ph}, '', {ph}, 0, {ph})
                    """,
                    (challenge_id, phone, provider, code_hash, expires_at, _utc_now_iso()),
                )
            return challenge_id

        return await self._run_db(_create)

    async def get_phone_otp_challenge(self, challenge_id: str) -> tuple[str, str, str]:
        ph = self._ph
        chal_tbl = self._t("verification_challenges")

        def _get() -> tuple[str, str, str]:
            self._run_ensure_schema()
            now_ts = int(time.time())
            with self._connect() as conn:  # type: ignore[attr-defined]
                row = conn.execute(
                    f"SELECT * FROM {chal_tbl} WHERE id = {ph} AND purpose = 'phone_otp'",
                    (challenge_id,),
                ).fetchone()
                if not row:
                    raise PermissionError("Invalid or expired phone OTP session.")
                if int(row["expires_at"]) < now_ts:
                    conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                    raise PermissionError("Phone OTP expired. Request a new code.")
                if int(row["attempts"]) >= 5:
                    conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                    raise PermissionError("Too many failed Phone OTP attempts. Request a new code.")
                return str(row["phone"]), str(row["email_code_hash"]), str(row["phone_code_hash"])

        return await self._run_db(_get)

    async def increment_phone_otp_attempt(self, challenge_id: str) -> int:
        ph = self._ph
        chal_tbl = self._t("verification_challenges")

        def _inc() -> int:
            self._run_ensure_schema()
            with self._connect_rw() as conn:
                row = conn.execute(
                    f"SELECT attempts FROM {chal_tbl} WHERE id = {ph} AND purpose = 'phone_otp'",
                    (challenge_id,),
                ).fetchone()
                if not row:
                    return 0
                next_attempts = int(row["attempts"]) + 1
                if next_attempts >= 5:
                    conn.execute(f"DELETE FROM {chal_tbl} WHERE id = {ph}", (challenge_id,))
                    return 0
                conn.execute(
                    f"UPDATE {chal_tbl} SET attempts = {ph} WHERE id = {ph}",
                    (next_attempts, challenge_id),
                )
                return max(0, 5 - next_attempts)

        return await self._run_db(_inc)

    async def consume_phone_otp_challenge(self, challenge_id: str) -> None:
        ph = self._ph
        chal_tbl = self._t("verification_challenges")

        def _del() -> None:
            self._run_ensure_schema()
            with self._connect_rw() as conn:
                conn.execute(
                    f"DELETE FROM {chal_tbl} WHERE id = {ph} AND purpose = 'phone_otp'",
                    (challenge_id,),
                )

        await self._run_db(_del)
