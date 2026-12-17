"""Shared base interfaces, auth crypto helpers, and dialect primitives."""

from abc import ABC, abstractmethod
import asyncio
import base64
from datetime import date, datetime, timedelta, UTC
import hashlib
import hmac
import json
from pathlib import Path
import secrets
from typing import Any, Literal

from app.config import Settings
from app.models import (
    ChatMessageOut,
    DocumentInfo,
    IngestJobStatus,
    SourceCitation,
    TextChunk,
    UsageStats,
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _today_str() -> str:
    return date.today().isoformat()


def _load_or_create_auth_secret(data_dir: Path) -> bytes:
    secret_path = data_dir / ".auth_secret"
    if secret_path.exists():
        return secret_path.read_text(encoding="utf-8").strip().encode("utf-8")
    secret = secrets.token_hex(32)
    secret_path.write_text(secret, encoding="utf-8")
    return secret.encode("utf-8")


_PBKDF2_ITERATIONS = 600_000
_LEGACY_PBKDF2_ITERATIONS = 100_000


class _AuthHelperMixin:
    """Shared password hashing (600k PBKDF2-SHA256 + legacy rehash), OTP generation, and HMAC tokens."""

    _auth_secret: bytes

    @staticmethod
    def _hash_password(
        password: str, salt_hex: str | None = None, iterations: int = _PBKDF2_ITERATIONS
    ) -> str:
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return f"pbkdf2_sha256${iterations}${salt.hex()}${derived.hex()}"

    @staticmethod
    def _parse_password_hash(stored_hash: str) -> tuple[int, str, str] | None:
        parts = stored_hash.split("$")
        if len(parts) == 2:
            return _LEGACY_PBKDF2_ITERATIONS, parts[0], parts[1]
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            try:
                return max(1, int(parts[1])), parts[2], parts[3]
            except ValueError:
                return None
        return None

    @classmethod
    def _needs_password_rehash(cls, stored_hash: str) -> bool:
        parsed = cls._parse_password_hash(stored_hash)
        return parsed is None or parsed[0] < _PBKDF2_ITERATIONS

    def _verify_password(self, password: str, stored_hash: str) -> bool:
        parsed = self._parse_password_hash(stored_hash)
        if not parsed:
            return False
        iterations, salt_hex, digest_hex = parsed
        try:
            salt = bytes.fromhex(salt_hex)
        except ValueError:
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()
        return hmac.compare_digest(candidate, digest_hex)

    def _issue_token(self, user_id: str, email: str, days: int = 7) -> str:
        exp = int((datetime.now(UTC) + timedelta(days=days)).timestamp())
        payload = json.dumps({"sub": user_id, "email": email, "exp": exp}).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        sig = hmac.new(self._auth_secret, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload_b64}.{sig}"

    def _decode_token(self, token: str) -> tuple[str, str]:
        try:
            payload_b64, sig = token.split(".", 1)
        except ValueError as exc:
            raise PermissionError("Malformed authentication token.") from exc
        expected_sig = hmac.new(
            self._auth_secret, payload_b64.encode("ascii"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            raise PermissionError("Invalid authentication token signature.")
        padding = "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(datetime.now(UTC).timestamp()):
            raise PermissionError("Session expired. Please sign in again.")
        return str(payload["sub"]), str(payload["email"])

    @staticmethod
    def _hash_otp(code: str) -> str:
        return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()

    @staticmethod
    def _generate_otp() -> str:
        return f"{secrets.randbelow(900000) + 100000}"


class _DialectMixin:
    """Common SQL dialect hooks so SQLite and Postgres share business queries cleanly."""

    _ph: str = "?"
    _tbl_prefix: str = ""
    _users_table: str = "local_users"
    _bool_true: str = "1"
    _bool_false: str = "0"
    _summaries_col: str = "summaries_json"
    _chat_sources_col: str = "sources_json"
    settings: Settings

    def _t(self, table_name: str) -> str:
        return f"{self._tbl_prefix}{table_name}"

    def _connect_rw(self) -> Any:
        return self._connect()  # type: ignore[attr-defined]

    async def _run_db(self, fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)


class BaseStore(ABC):
    """Repository interface shared by local SQLite and Neon Lakebase Postgres backends."""

    backend_name: Literal["local_sqlite", "neon_postgres"]

    @abstractmethod
    async def verify_user(
        self, bearer_token: str | None
    ) -> tuple[str, str, str, Literal["neon_auth", "local_auth"]]:
        """Resolve (user_id, email, phone, auth_mode) from bearer credentials."""

    @abstractmethod
    async def save_document(
        self,
        user_id: str,
        filename: str,
        file_bytes: bytes,
        file_hash: str,
        page_count: int,
        chunks: list[TextChunk],
        document_id: str | None = None,
    ) -> DocumentInfo:
        """Persist document metadata, raw PDF bytes, and chunk embeddings."""

    @abstractmethod
    async def list_documents(self, user_id: str) -> list[DocumentInfo]:
        """List all documents owned by user_id."""

    @abstractmethod
    async def get_document(self, user_id: str, document_id: str) -> DocumentInfo | None:
        """Fetch a single document owned by user_id."""

    @abstractmethod
    async def get_document_file(self, user_id: str, document_id: str) -> tuple[str, bytes] | None:
        """Return (filename, pdf_bytes) for PDF preview."""

    @abstractmethod
    async def delete_document(self, user_id: str, document_id: str) -> bool:
        """Delete a document and its chunks/history."""

    @abstractmethod
    async def get_document_chunks(self, user_id: str, document_id: str) -> list[dict]:
        """Return all ordered text chunks for a document."""

    @abstractmethod
    async def save_summary(
        self, user_id: str, document_id: str, mode: str, content: str
    ) -> None:
        """Cache generated summary text for a document mode."""

    @abstractmethod
    async def search_chunks_hybrid(
        self,
        user_id: str,
        query: str,
        query_embedding: list[float],
        document_id: str | None = None,
        top_k: int = 5,
    ) -> list[SourceCitation]:
        """Run hybrid semantic + keyword search scoped to user_id."""

    async def get_neighbor_chunks(
        self,
        user_id: str,
        targets: list[tuple[str, int]],
        window: int = 1,
    ) -> dict[tuple[str, int], list[dict]]:
        """Fetch neighboring chunks within ±window indices for context expansion."""
        return {}

    @abstractmethod
    async def add_chat_message(
        self,
        user_id: str,
        document_id: str,
        role: Literal["user", "assistant"],
        content: str,
        sources: list[SourceCitation] | None = None,
    ) -> ChatMessageOut:
        """Persist a chat message."""

    @abstractmethod
    async def list_chat_messages(
        self, user_id: str, document_id: str, limit: int = 40
    ) -> list[ChatMessageOut]:
        """Fetch chronological chat history for a document."""

    @abstractmethod
    async def clear_chat_messages(self, user_id: str, document_id: str) -> int:
        """Delete chat history for a document and return removed count."""

    @abstractmethod
    async def get_usage(self, user_id: str) -> UsageStats:
        """Fetch daily usage counts against SaaS free-tier quotas."""

    @abstractmethod
    async def increment_usage(
        self, user_id: str, kind: Literal["upload", "query"]
    ) -> UsageStats:
        """Increment daily upload or query counter."""

    @abstractmethod
    async def delete_user_account(self, user_id: str) -> int:
        """Permanently delete a user account, its uploaded PDFs, and usage data."""

    @abstractmethod
    async def check_rate_limit(
        self, bucket_key: str, limit: int, window_seconds: int
    ) -> tuple[bool, int]:
        """Atomically increment and evaluate a rate limit window -> (allowed, retry_after)."""

    @abstractmethod
    async def check_login_lockout(self, email: str) -> int:
        """Return remaining lockout seconds (0 if unlocked)."""

    @abstractmethod
    async def record_login_failure(
        self, email: str, max_failures: int = 5, lockout_seconds: int = 900
    ) -> int:
        """Increment failed login attempts; returns lockout seconds if threshold reached."""

    @abstractmethod
    async def clear_login_failures(self, email: str) -> None:
        """Clear failed login counter after successful sign-in."""

    @abstractmethod
    async def create_phone_otp_challenge(
        self, phone: str, provider: str, code: str = "", ttl_seconds: int = 600
    ) -> str:
        """Create a server-side single-use Phone OTP challenge record."""

    @abstractmethod
    async def get_phone_otp_challenge(self, challenge_id: str) -> tuple[str, str, str]:
        """Validate expiry/attempts (<5) and return (phone, provider, code_hash)."""

    @abstractmethod
    async def increment_phone_otp_attempt(self, challenge_id: str) -> int:
        """Record a failed OTP attempt and purge after 5 attempts; return remaining attempts."""

    @abstractmethod
    async def consume_phone_otp_challenge(self, challenge_id: str) -> None:
        """Delete a phone OTP challenge after single successful verification."""

    @abstractmethod
    async def get_cached_embeddings(
        self, file_hash: str, model_name: str, chunk_size: int, chunk_overlap: int
    ) -> list[dict] | None:
        """Return cached chunk embeddings for an identical file_hash & chunk config, if present."""

    @abstractmethod
    async def save_cached_embeddings(
        self,
        file_hash: str,
        model_name: str,
        chunk_size: int,
        chunk_overlap: int,
        chunks_payload: list[dict],
    ) -> None:
        """Persist computed chunk embeddings keyed by file_hash so re-uploads are instant."""

    @abstractmethod
    async def create_ingest_job(self, user_id: str, job_id: str, filename: str) -> IngestJobStatus:
        """Create a background ingestion tracking record."""

    @abstractmethod
    async def update_ingest_job(
        self,
        user_id: str,
        job_id: str,
        *,
        status: Literal[
            "queued", "extracting", "chunking", "embedding", "saving", "completed", "failed"
        ],
        progress_pct: int,
        message: str,
        cache_hit: bool = False,
        document: DocumentInfo | None = None,
        error: str = "",
    ) -> None:
        """Update background ingestion progress state."""

    @abstractmethod
    async def get_ingest_job(self, user_id: str, job_id: str) -> IngestJobStatus | None:
        """Fetch current background ingestion job status scoped to user_id."""

    async def get_workspace_snapshot(self, user_id: str) -> tuple[UsageStats, list[DocumentInfo]]:
        """Fetch usage, documents, and collection assignments together."""
        usage = await self.get_usage(user_id)
        docs = await self.list_documents(user_id)
        try:
            cols, doc_map = await self.list_collections(user_id)
            col_names = {c.id: c.name for c in cols}
            for d in docs:
                cid = doc_map.get(d.id)
                d.collection_id = cid
                d.collection_name = col_names.get(cid, "") if cid else ""
        except NotImplementedError:
            pass
        return usage, docs

    async def save_answer_feedback(
        self,
        user_id: str,
        document_id: str,
        message_id: str,
        rating: str,
        comment: str = "",
    ) -> Any:
        """Persist or update user feedback on an AI answer."""
        raise NotImplementedError

    async def list_eval_feedback(self, user_id: str, limit: int = 100) -> Any:
        """Return aggregated feedback and review rows for workspace evaluation."""
        raise NotImplementedError

    async def list_collections(self, user_id: str) -> tuple[list[Any], dict[str, str]]:
        """Return collections list and document->collection_id map."""
        raise NotImplementedError

    async def create_collection(self, user_id: str, name: str, color: str = "#6366f1") -> Any:
        """Create a document folder / collection."""
        raise NotImplementedError

    async def delete_collection(self, user_id: str, collection_id: str) -> bool:
        """Delete a document collection."""
        raise NotImplementedError

    async def set_document_collection(
        self,
        user_id: str,
        document_id: str,
        collection_id: str | None,
    ) -> dict[str, str | None]:
        """Assign or unassign a document's collection."""
        raise NotImplementedError

    async def create_share_link(
        self,
        user_id: str,
        document_id: str,
        include_summary: bool = True,
        include_chat: bool = True,
        summary_mode: str = "executive",
        expires_hours: int = 168,
    ) -> Any:
        """Create a read-only share link for a document."""
        raise NotImplementedError

    async def revoke_share_link(self, user_id: str, document_id: str, token: str) -> bool:
        """Revoke an existing read-only share link."""
        raise NotImplementedError

    async def get_shared_document(self, token: str) -> Any:
        """Fetch read-only shared summary/chat snapshot by token."""
        raise NotImplementedError
