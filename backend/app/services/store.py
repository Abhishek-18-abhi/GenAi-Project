"""Document, vector, chat, auth, and usage persistence for SQLite and Neon Lakebase Postgres."""

from abc import ABC, abstractmethod
import asyncio
import base64
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import math
from pathlib import Path
import queue
import secrets
import sqlite3
import ssl
import threading
import time
from typing import Any, Literal
from urllib.parse import parse_qs, unquote, urlparse
import uuid

import boto3
from botocore.config import Config as BotoConfig
import jwt
import pg8000.dbapi

from app.config import Settings, resolve_hmac_secret
from app.models import (
    ChatMessageOut,
    DocumentInfo,
    SourceCitation,
    TextChunk,
    UsageStats,
)
from app.services.retrieval import hybrid_rank_chunks

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_str() -> str:
    return date.today().isoformat()


def _load_or_create_auth_secret(data_dir: Path) -> bytes:
    secret_path = data_dir / ".auth_secret"
    if secret_path.exists():
        return secret_path.read_text(encoding="utf-8").strip().encode("utf-8")
    secret = secrets.token_hex(32)
    secret_path.write_text(secret, encoding="utf-8")
    return secret.encode("utf-8")


class _AuthHelperMixin:
    """Shared password hashing, OTP generation, and HMAC session tokens."""

    _auth_secret: bytes

    @staticmethod
    def _hash_password(password: str, salt_hex: str | None = None) -> str:
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
        return f"{salt.hex()}${derived.hex()}"

    def _verify_password(self, password: str, stored_hash: str) -> bool:
        try:
            salt_hex, digest_hex = stored_hash.split("$", 1)
        except ValueError:
            return False
        candidate = self._hash_password(password, salt_hex).split("$", 1)[1]
        return hmac.compare_digest(candidate, digest_hex)

    def _issue_token(self, user_id: str, email: str, days: int = 7) -> str:
        exp = int((datetime.now(timezone.utc) + timedelta(days=days)).timestamp())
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
        if int(payload.get("exp", 0)) < int(datetime.now(timezone.utc).timestamp()):
            raise PermissionError("Session expired. Please sign in again.")
        return str(payload["sub"]), str(payload["email"])

    @staticmethod
    def _hash_otp(code: str) -> str:
        return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()

    @staticmethod
    def _generate_otp() -> str:
        return f"{secrets.randbelow(900000) + 100000}"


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

    async def get_workspace_snapshot(self, user_id: str) -> tuple[UsageStats, list[DocumentInfo]]:
        """Fetch usage and documents together (subclasses may fuse into a single DB trip)."""
        usage = await self.get_usage(user_id)
        docs = await self.list_documents(user_id)
        return usage, docs


class LocalSQLiteStore(_AuthHelperMixin, BaseStore):
    """Zero-config SQLite + filesystem store for local offline/test execution."""

    backend_name = "local_sqlite"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path = settings.data_dir / "documind.db"
        self.uploads_dir = settings.uploads_dir
        self._auth_secret = resolve_hmac_secret(settings)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL,
                    page_count INTEGER NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    file_hash TEXT NOT NULL,
                    storage_path TEXT NOT NULL,
                    summaries_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_local_docs_user
                    ON documents (user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS document_chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL,
                    page_number INTEGER NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_local_chunks_doc
                    ON document_chunks (user_id, document_id, chunk_index);

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_local_chat_doc
                    ON chat_messages (user_id, document_id, created_at ASC);

                CREATE TABLE IF NOT EXISTS local_users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    phone TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    email_verified INTEGER NOT NULL DEFAULT 1,
                    phone_verified INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS verification_challenges (
                    id TEXT PRIMARY KEY,
                    purpose TEXT NOT NULL,
                    email TEXT NOT NULL,
                    phone TEXT NOT NULL DEFAULT '',
                    email_code_hash TEXT NOT NULL,
                    phone_code_hash TEXT NOT NULL DEFAULT '',
                    pending_password_hash TEXT NOT NULL DEFAULT '',
                    expires_at INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id TEXT NOT NULL,
                    usage_date TEXT NOT NULL,
                    uploads_count INTEGER NOT NULL DEFAULT 0,
                    queries_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date)
                );
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(local_users)").fetchall()
            }
            if "phone" not in cols:
                conn.execute("ALTER TABLE local_users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
            if "email_verified" not in cols:
                conn.execute(
                    "ALTER TABLE local_users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 1"
                )
            if "phone_verified" not in cols:
                conn.execute(
                    "ALTER TABLE local_users ADD COLUMN phone_verified INTEGER NOT NULL DEFAULT 1"
                )

    @staticmethod
    def _row_to_document(row: sqlite3.Row) -> DocumentInfo:
        return DocumentInfo(
            id=row["id"],
            user_id=row["user_id"],
            filename=row["filename"],
            file_size_bytes=row["file_size_bytes"],
            page_count=row["page_count"],
            chunk_count=row["chunk_count"],
            file_hash=row["file_hash"],
            summaries=json.loads(row["summaries_json"] or "{}"),
            created_at=row["created_at"],
        )

    async def verify_user(
        self, bearer_token: str | None
    ) -> tuple[str, str, str, Literal["neon_auth", "local_auth"]]:
        if not bearer_token:
            raise PermissionError("Authentication required. Please sign in or register.")
        uid, email = self._decode_token(bearer_token)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, email, phone, email_verified, phone_verified FROM local_users WHERE id = ?",
                (uid,),
            ).fetchone()
        if not row or not row["email_verified"] or not row["phone_verified"]:
            raise PermissionError("Account not found or verification incomplete.")
        return uid, row["email"], row["phone"] or "", "local_auth"

    def create_registration_challenge(
        self, email: str, phone: str, password: str
    ) -> tuple[str, str, str]:
        norm_email = email.strip().lower()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM local_users WHERE email = ?", (norm_email,)
            ).fetchone()
            if existing:
                raise ValueError("An account with this email is already registered.")
            conn.execute(
                "DELETE FROM verification_challenges WHERE email = ? AND purpose = 'register'",
                (norm_email,),
            )
            challenge_id = str(uuid.uuid4())
            email_code = self._generate_otp()
            phone_code = self._generate_otp()
            expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
            conn.execute(
                """
                INSERT INTO verification_challenges (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts, created_at
                ) VALUES (?, 'register', ?, ?, ?, ?, ?, ?, 0, ?)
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
        now_ts = int(datetime.now(timezone.utc).timestamp())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM verification_challenges WHERE id = ? AND purpose = 'register'",
                (challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired registration session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute("DELETE FROM verification_challenges WHERE id = ?", (challenge_id,))
                raise PermissionError("Verification codes expired. Please register again.")
            if int(row["attempts"]) >= 5:
                conn.execute("DELETE FROM verification_challenges WHERE id = ?", (challenge_id,))
                raise PermissionError("Too many failed attempts. Please register again.")

            email_ok = hmac.compare_digest(self._hash_otp(email_code), row["email_code_hash"])
            is_email_fallback = row["phone_code_hash"] == "__EMAIL_FALLBACK__"
            phone_ok = True if is_email_fallback else hmac.compare_digest(
                self._hash_otp(phone_code), row["phone_code_hash"]
            )
            if not email_ok or not phone_ok:
                conn.execute(
                    "UPDATE verification_challenges SET attempts = attempts + 1 WHERE id = ?",
                    (challenge_id,),
                )
                if not email_ok and not phone_ok:
                    raise PermissionError("Both Email and Phone OTP codes are incorrect.")
                if not email_ok:
                    raise PermissionError("Email verification code is incorrect.")
                raise PermissionError("Phone OTP code is incorrect.")

            user_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO local_users (
                    id, email, phone, password_hash, email_verified, phone_verified, created_at
                ) VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    user_id,
                    row["email"],
                    row["phone"],
                    row["pending_password_hash"],
                    0 if is_email_fallback else 1,
                    _utc_now_iso(),
                ),
            )
            conn.execute("DELETE FROM verification_challenges WHERE id = ?", (challenge_id,))
        return self._issue_token(user_id, row["email"]), user_id, row["email"], row["phone"]

    def allow_email_fallback_for_registration(self, challenge_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE verification_challenges SET phone_code_hash = '__EMAIL_FALLBACK__' WHERE id = ? AND purpose = 'register'",
                (challenge_id,),
            )

    def authenticate_local_user(self, email: str, password: str) -> tuple[str, str, str, str]:
        norm_email = email.strip().lower()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, email, phone, password_hash FROM local_users WHERE email = ?",
                (norm_email,),
            ).fetchone()
        if not row or not self._verify_password(password, row["password_hash"]):
            raise PermissionError("Invalid email or password.")
        return (
            self._issue_token(row["id"], row["email"]),
            row["id"],
            row["email"],
            row["phone"] or "",
        )

    def create_password_reset_challenge(self, email: str) -> tuple[str, str, str]:
        norm_email = email.strip().lower()
        with self._connect() as conn:
            user_row = conn.execute(
                "SELECT id, email FROM local_users WHERE email = ?", (norm_email,)
            ).fetchone()
            if not user_row:
                raise LookupError("No registered account found with this email address.")
            conn.execute(
                "DELETE FROM verification_challenges WHERE email = ? AND purpose IN ('reset_request', 'reset_verify')",
                (norm_email,),
            )
            challenge_id = str(uuid.uuid4())
            code = self._generate_otp()
            expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
            conn.execute(
                """
                INSERT INTO verification_challenges (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts, created_at
                ) VALUES (?, 'reset_request', ?, '', ?, '', '', ?, 0, ?)
                """,
                (challenge_id, norm_email, self._hash_otp(code), expires_at, _utc_now_iso()),
            )
        return challenge_id, norm_email, code

    def stage_new_password_with_email_verification(
        self, challenge_id: str, reset_code: str, new_password: str
    ) -> tuple[str, str, str]:
        now_ts = int(datetime.now(timezone.utc).timestamp())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM verification_challenges WHERE id = ? AND purpose = 'reset_request'",
                (challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired password reset session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute("DELETE FROM verification_challenges WHERE id = ?", (challenge_id,))
                raise PermissionError("Reset code expired. Please request a new reset.")
            if int(row["attempts"]) >= 5:
                conn.execute("DELETE FROM verification_challenges WHERE id = ?", (challenge_id,))
                raise PermissionError("Too many failed attempts. Please start again.")
            if not hmac.compare_digest(self._hash_otp(reset_code), row["email_code_hash"]):
                conn.execute(
                    "UPDATE verification_challenges SET attempts = attempts + 1 WHERE id = ?",
                    (challenge_id,),
                )
                raise PermissionError("Reset code sent to your email is incorrect.")

            verify_id = str(uuid.uuid4())
            verify_code = self._generate_otp()
            expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
            conn.execute("DELETE FROM verification_challenges WHERE id = ?", (challenge_id,))
            conn.execute(
                """
                INSERT INTO verification_challenges (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts, created_at
                ) VALUES (?, 'reset_verify', ?, '', ?, '', ?, ?, 0, ?)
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
        return verify_id, row["email"], verify_code

    def confirm_password_reset_verification(
        self, verify_challenge_id: str, verification_code: str
    ) -> str:
        now_ts = int(datetime.now(timezone.utc).timestamp())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM verification_challenges WHERE id = ? AND purpose = 'reset_verify'",
                (verify_challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired verification session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute(
                    "DELETE FROM verification_challenges WHERE id = ?", (verify_challenge_id,)
                )
                raise PermissionError("Verification code expired. Please restart password reset.")
            if int(row["attempts"]) >= 5:
                conn.execute(
                    "DELETE FROM verification_challenges WHERE id = ?", (verify_challenge_id,)
                )
                raise PermissionError("Too many failed attempts.")
            if not hmac.compare_digest(self._hash_otp(verification_code), row["email_code_hash"]):
                conn.execute(
                    "UPDATE verification_challenges SET attempts = attempts + 1 WHERE id = ?",
                    (verify_challenge_id,),
                )
                raise PermissionError("Email verification code is incorrect.")

            conn.execute(
                "UPDATE local_users SET password_hash = ? WHERE email = ?",
                (row["pending_password_hash"], row["email"]),
            )
            conn.execute("DELETE FROM verification_challenges WHERE id = ?", (verify_challenge_id,))
        return str(row["email"])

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
        doc_id = document_id or str(uuid.uuid4())
        created_at = _utc_now_iso()
        user_dir = self.uploads_dir / user_id
        user_dir.mkdir(parents=True, exist_ok=True)
        pdf_path = user_dir / f"{doc_id}.pdf"
        pdf_path.write_bytes(file_bytes)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    id, user_id, filename, file_size_bytes, page_count,
                    chunk_count, file_hash, storage_path, summaries_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?)
                """,
                (
                    doc_id,
                    user_id,
                    filename,
                    len(file_bytes),
                    page_count,
                    len(chunks),
                    file_hash,
                    str(pdf_path),
                    created_at,
                ),
            )
            conn.executemany(
                """
                INSERT INTO document_chunks (
                    id, document_id, user_id, page_number, chunk_index,
                    content, embedding_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(uuid.uuid4()),
                        doc_id,
                        user_id,
                        chunk.page_number,
                        chunk.chunk_index,
                        chunk.content,
                        json.dumps(chunk.embedding),
                        created_at,
                    )
                    for chunk in chunks
                ],
            )
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ? AND user_id = ?",
                (doc_id, user_id),
            ).fetchone()

        assert row is not None
        return self._row_to_document(row)

    async def list_documents(self, user_id: str) -> list[DocumentInfo]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        return [self._row_to_document(row) for row in rows]

    async def get_document(self, user_id: str, document_id: str) -> DocumentInfo | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            ).fetchone()
        return self._row_to_document(row) if row else None

    async def get_document_file(self, user_id: str, document_id: str) -> tuple[str, bytes] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT filename, storage_path FROM documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            ).fetchone()
        if not row:
            return None
        path = Path(row["storage_path"])
        if not path.exists():
            return None
        return row["filename"], path.read_bytes()

    async def delete_document(self, user_id: str, document_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT storage_path FROM documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            ).fetchone()
            if not row:
                return False
            storage_path = Path(row["storage_path"])
            conn.execute(
                "DELETE FROM documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            )
        if storage_path.exists():
            storage_path.unlink(missing_ok=True)
        return True

    async def get_document_chunks(self, user_id: str, document_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.document_id, d.filename, c.page_number, c.chunk_index, c.content
                FROM document_chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE c.user_id = ? AND c.document_id = ?
                ORDER BY c.chunk_index ASC
                """,
                (user_id, document_id),
            ).fetchall()
        return [dict(row) for row in rows]

    async def save_summary(
        self, user_id: str, document_id: str, mode: str, content: str
    ) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT summaries_json FROM documents WHERE id = ? AND user_id = ?",
                (document_id, user_id),
            ).fetchone()
            if not row:
                return
            summaries = json.loads(row["summaries_json"] or "{}")
            summaries[mode] = content
            conn.execute(
                "UPDATE documents SET summaries_json = ? WHERE id = ? AND user_id = ?",
                (json.dumps(summaries), document_id, user_id),
            )

    async def search_chunks_hybrid(
        self,
        user_id: str,
        query: str,
        query_embedding: list[float],
        document_id: str | None = None,
        top_k: int = 5,
    ) -> list[SourceCitation]:
        sql = """
            SELECT c.id, c.document_id, d.filename, c.page_number,
                   c.chunk_index, c.content, c.embedding_json
            FROM document_chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.user_id = ?
        """
        params: list[str] = [user_id]
        if document_id is not None:
            sql += " AND c.document_id = ?"
            params.append(document_id)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        candidates = [
            {
                "id": row["id"],
                "document_id": row["document_id"],
                "filename": row["filename"],
                "page_number": row["page_number"],
                "chunk_index": row["chunk_index"],
                "content": row["content"],
                "embedding": json.loads(row["embedding_json"] or "[]"),
            }
            for row in rows
        ]
        return hybrid_rank_chunks(query, query_embedding, candidates, top_k=top_k)

    async def add_chat_message(
        self,
        user_id: str,
        document_id: str,
        role: Literal["user", "assistant"],
        content: str,
        sources: list[SourceCitation] | None = None,
    ) -> ChatMessageOut:
        msg_id = str(uuid.uuid4())
        created_at = _utc_now_iso()
        serialized_sources = [src.model_dump() for src in (sources or [])]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, document_id, user_id, role, content, sources_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    document_id,
                    user_id,
                    role,
                    content,
                    json.dumps(serialized_sources),
                    created_at,
                ),
            )
        return ChatMessageOut(
            id=msg_id,
            document_id=document_id,
            role=role,
            content=content,
            sources=sources or [],
            created_at=created_at,
        )

    async def list_chat_messages(
        self, user_id: str, document_id: str, limit: int = 40
    ) -> list[ChatMessageOut]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE user_id = ? AND document_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (user_id, document_id, limit),
            ).fetchall()
        return [
            ChatMessageOut(
                id=row["id"],
                document_id=row["document_id"],
                role=row["role"],
                content=row["content"],
                sources=[SourceCitation(**s) for s in json.loads(row["sources_json"] or "[]")],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def clear_chat_messages(self, user_id: str, document_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM chat_messages WHERE user_id = ? AND document_id = ?",
                (user_id, document_id),
            )
        return cur.rowcount

    async def get_usage(self, user_id: str) -> UsageStats:
        today = _today_str()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT uploads_count, queries_count FROM daily_usage WHERE user_id = ? AND usage_date = ?",
                (user_id, today),
            ).fetchone()
        uploads = row["uploads_count"] if row else 0
        queries = row["queries_count"] if row else 0
        return UsageStats(
            date=today,
            uploads_used=uploads,
            uploads_limit=self.settings.free_daily_upload_limit,
            queries_used=queries,
            queries_limit=self.settings.free_daily_query_limit,
        )

    async def increment_usage(
        self, user_id: str, kind: Literal["upload", "query"]
    ) -> UsageStats:
        today = _today_str()
        col = "uploads_count" if kind == "upload" else "queries_count"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_usage (user_id, usage_date, uploads_count, queries_count)
                VALUES (?, ?, 0, 0)
                ON CONFLICT(user_id, usage_date) DO NOTHING
                """,
                (user_id, today),
            )
            conn.execute(
                f"UPDATE daily_usage SET {col} = {col} + 1 WHERE user_id = ? AND usage_date = ?",
                (user_id, today),
            )
        return await self.get_usage(user_id)

    async def delete_user_account(self, user_id: str) -> int:
        with self._connect() as conn:
            docs = conn.execute(
                "SELECT id, storage_path FROM documents WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            user_row = conn.execute(
                "SELECT email FROM local_users WHERE id = ?",
                (user_id,),
            ).fetchone()
            conn.execute("DELETE FROM documents WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM daily_usage WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM local_users WHERE id = ?", (user_id,))
            if user_row and user_row["email"]:
                conn.execute(
                    "DELETE FROM verification_challenges WHERE email = ?",
                    (user_row["email"],),
                )

        for doc in docs:
            if doc["storage_path"]:
                try:
                    Path(doc["storage_path"]).unlink(missing_ok=True)
                except OSError:
                    pass
        return len(docs)


class _PgResultCursor:
    """Thin dict-row wrapper over pg8000 DB-API cursor."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount or 0)

    def _to_dict(self, row: tuple | None) -> dict | None:
        if row is None or not self._cursor.description:
            return None
        cols = [col[0] for col in self._cursor.description]
        return dict(zip(cols, row))

    def fetchone(self) -> dict | None:
        return self._to_dict(self._cursor.fetchone())

    def fetchall(self) -> list[dict]:
        rows = self._cursor.fetchall()
        if not rows or not self._cursor.description:
            return []
        cols = [col[0] for col in self._cursor.description]
        return [dict(zip(cols, row)) for row in rows]

    def executemany(self, sql: str, seq_of_params: list[tuple]) -> None:
        self._cursor.executemany(sql, seq_of_params)

    def __enter__(self) -> "_PgResultCursor":
        return self

    def __exit__(self, *args: object) -> None:
        self._cursor.close()


def _sql_literal(val: Any) -> str:
    """Safely encode a Python parameter as a Postgres SimpleQuery literal."""
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"Non-finite float parameter: {val!r}")
        return repr(val)
    if isinstance(val, (bytes, bytearray, memoryview)):
        return f"decode('{bytes(val).hex()}', 'hex')"
    text = str(val).replace("\x00", "")
    return "'" + text.replace("'", "''") + "'"


def _bind_simple_sql(sql: str, params: tuple | list) -> str:
    """Bind %s placeholders outside SQL literals/comments into a single SimpleQuery string."""
    out: list[str] = []
    i = 0
    n = len(sql)
    idx = 0
    in_single = False
    in_dollar = False

    while i < n:
        if not in_single and not in_dollar:
            if sql.startswith("--", i):
                nl = sql.find("\n", i)
                if nl == -1:
                    out.append(sql[i:])
                    break
                out.append(sql[i : nl + 1])
                i = nl + 1
                continue
            if sql.startswith("/*", i):
                end_comment = sql.find("*/", i + 2)
                if end_comment == -1:
                    out.append(sql[i:])
                    break
                out.append(sql[i : end_comment + 2])
                i = end_comment + 2
                continue
            if sql.startswith("$$", i):
                in_dollar = True
                out.append("$$")
                i += 2
                continue
            if sql[i] == "'":
                in_single = True
                out.append("'")
                i += 1
                continue
            if sql.startswith("%s", i):
                if idx >= len(params):
                    raise ValueError(f"Not enough SQL parameters for placeholders (index {idx})")
                out.append(_sql_literal(params[idx]))
                idx += 1
                i += 2
                continue
            out.append(sql[i])
            i += 1
            continue

        if in_dollar:
            if sql.startswith("$$", i):
                in_dollar = False
                out.append("$$")
                i += 2
            else:
                out.append(sql[i])
                i += 1
            continue

        # inside single-quoted literal
        ch = sql[i]
        out.append(ch)
        if ch == "'":
            if i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = False
        i += 1

    if idx != len(params):
        raise ValueError(f"Expected {idx} SQL parameters, got {len(params)}")
    return "".join(out)


class _PgConnectionPool:
    """Bounded LIFO pool of warm TLS pg8000 connections to avoid per-query handshakes."""

    def __init__(
        self,
        dsn: str,
        autocommit: bool = True,
        max_size: int = 6,
        max_idle_seconds: float = 120.0,
    ) -> None:
        self._dsn = dsn
        self._autocommit = autocommit
        self._pool: queue.LifoQueue[tuple[Any, float]] = queue.LifoQueue(maxsize=max_size)
        self._max_idle_seconds = max_idle_seconds

    def acquire(self) -> tuple[Any, bool]:
        now = time.monotonic()
        while True:
            try:
                raw_conn, last_used = self._pool.get_nowait()
            except queue.Empty:
                return _open_raw_pg8000(self._dsn, autocommit=self._autocommit), False
            if now - last_used <= self._max_idle_seconds:
                return raw_conn, True
            try:
                raw_conn.close()
            except Exception:
                pass

    def release(self, raw_conn: Any, healthy: bool = True) -> None:
        if healthy:
            try:
                self._pool.put_nowait((raw_conn, time.monotonic()))
                return
            except queue.Full:
                pass
        try:
            raw_conn.close()
        except Exception:
            pass


class _PgConnectionWrapper:
    """Context-managed pg8000 connection using 1-RTT SimpleQuery and pool recovery."""

    def __init__(
        self,
        raw_conn: Any,
        manage_tx: bool = False,
        pool: _PgConnectionPool | None = None,
        from_pool: bool = False,
    ) -> None:
        self._conn = raw_conn
        self._manage_tx = manage_tx
        self._pool = pool
        self._from_pool = from_pool
        self._used = False

    def execute(self, sql: str, params: tuple | None = None) -> _PgResultCursor:
        # Calling cur.execute(bound_sql) with no args selects pg8000's 1-packet execute_simple
        # path instead of 3-RTT Extended Query (PARSE/DESCRIBE/BIND) and avoids PgBouncer 08P01.
        bound_sql = _bind_simple_sql(sql, params) if params is not None else sql
        try:
            cur = self._conn.cursor()
            cur.execute(bound_sql)
            self._used = True
            return _PgResultCursor(cur)
        except (pg8000.exceptions.InterfaceError, OSError, EOFError):
            if not self._from_pool or self._used or self._pool is None:
                raise
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = _open_raw_pg8000(self._pool._dsn, autocommit=not self._manage_tx)
            self._from_pool = False
            cur = self._conn.cursor()
            cur.execute(bound_sql)
            self._used = True
            return _PgResultCursor(cur)

    def cursor(self) -> _PgResultCursor:
        return _PgResultCursor(self._conn.cursor())

    def __enter__(self) -> "_PgConnectionWrapper":
        return self

    def __exit__(self, exc_type: object, *args: object) -> None:
        healthy = exc_type is None
        try:
            if self._manage_tx:
                if exc_type is None:
                    self._conn.commit()
                else:
                    self._conn.rollback()
        except Exception:
            healthy = False
        finally:
            if self._pool is not None:
                self._pool.release(self._conn, healthy=healthy)
            else:
                try:
                    self._conn.close()
                except Exception:
                    pass


def _open_raw_pg8000(dsn: str, autocommit: bool = False) -> Any:
    """Open a raw TLS-enabled pg8000 DB-API connection."""
    parsed = urlparse(dsn)
    query = parse_qs(parsed.query)
    sslmode = (query.get("sslmode") or ["require"])[0]
    ssl_ctx = None if sslmode == "disable" else ssl.create_default_context()
    raw = pg8000.dbapi.connect(
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        database=unquote((parsed.path or "/neondb").lstrip("/")),
        ssl_context=ssl_ctx,
        timeout=20,
    )
    # Pin PgBouncer transaction-pooled backends across pg8000 PARSE/DESCRIBE/BIND steps
    raw.autocommit = autocommit
    return raw


def connect_pg8000(dsn: str, autocommit: bool = False) -> _PgConnectionWrapper:
    """Open a TLS-enabled pure-Python pg8000 connection from a Postgres URL."""
    raw = _open_raw_pg8000(dsn, autocommit=autocommit)
    return _PgConnectionWrapper(raw, manage_tx=not autocommit)


def _split_sql_statements(sql: str) -> list[str]:
    """Split a SQL script into statements while preserving $$...$$ blocks and strings."""
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_dollar = False

    while i < n:
        if not in_single and not in_dollar and sql.startswith("--", i):
            nl = sql.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        if not in_single and sql.startswith("$$", i):
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        ch = sql[i]
        if ch == "'" and not in_dollar:
            if in_single and i + 1 < n and sql[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_single = not in_single
        if ch == ";" and not in_single and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


class NeonPostgresStore(_AuthHelperMixin, BaseStore):
    """Cloud SaaS persistence backed by Neon Lakebase Postgres (pgvector), Neon Auth, and Object Storage."""

    backend_name = "neon_postgres"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.pooled_dsn = settings.database_url.strip() or settings.database_url_unpooled.strip()
        self.direct_dsn = settings.database_url_unpooled.strip() or self.pooled_dsn
        self._auth_secret = resolve_hmac_secret(settings)
        self._jwks_client: jwt.PyJWKClient | None = (
            jwt.PyJWKClient(
                settings.neon_auth_jwks_url.strip(),
                cache_jwk_set=True,
                lifespan=3600,
                timeout=10,
            )
            if settings.is_neon_auth_enabled
            else None
        )
        self._pool = _PgConnectionPool(self.pooled_dsn, autocommit=True)
        self._tx_pool = _PgConnectionPool(self.pooled_dsn, autocommit=False, max_size=3)
        self._s3_client: Any = (
            boto3.client(
                "s3",
                endpoint_url=settings.aws_endpoint_url_s3.strip(),
                aws_access_key_id=settings.aws_access_key_id.strip(),
                aws_secret_access_key=settings.aws_secret_access_key.strip(),
                region_name=settings.aws_region.strip() or "us-east-2",
                config=BotoConfig(
                    s3={"addressing_style": "path"},
                    connect_timeout=8,
                    read_timeout=30,
                    retries={"max_attempts": 1},
                ),
            )
            if settings.is_object_storage_enabled
            else None
        )
        self._schema_initialized = False
        self._schema_lock = threading.Lock()

    def _connect(self, direct: bool = False, tx: bool = False) -> _PgConnectionWrapper:
        if direct:
            last_exc: Exception | None = None
            for attempt in range(2):
                try:
                    return connect_pg8000(self.direct_dsn, autocommit=True)
                except Exception as exc:
                    last_exc = exc
                    if attempt == 0:
                        time.sleep(0.25)
            assert last_exc is not None
            raise last_exc
        if tx:
            raw_conn, reused = self._tx_pool.acquire()
            return _PgConnectionWrapper(raw_conn, manage_tx=True, pool=self._tx_pool, from_pool=reused)
        raw_conn, reused = self._pool.acquire()
        return _PgConnectionWrapper(raw_conn, manage_tx=False, pool=self._pool, from_pool=reused)

    def ensure_schema(self) -> None:
        if self._schema_initialized:
            return
        with self._schema_lock:
            if self._schema_initialized:
                return
            with self._connect() as check_conn:
                existing = check_conn.execute(
                    """
                    SELECT
                        to_regclass('public.documents') AS docs_tbl,
                        to_regproc('public.match_chunks_hybrid') AS hybrid_fn
                    """
                ).fetchone()
            if existing and existing.get("docs_tbl") and existing.get("hybrid_fn"):
                self._schema_initialized = True
                return

            schema_path = Path(__file__).resolve().parents[3] / "neon" / "schema.sql"
            if not schema_path.exists():
                schema_path = Path(__file__).resolve().parents[2] / "neon" / "schema.sql"
            if schema_path.exists():
                sql = schema_path.read_text(encoding="utf-8")
                with self._connect(direct=True) as conn:
                    for stmt in _split_sql_statements(sql):
                        conn.execute(stmt)
            self._schema_initialized = True

    def _run_sync(self, fn, *args, **kwargs):
        self.ensure_schema()
        return fn(*args, **kwargs)

    @staticmethod
    def _vector_literal(values: list[float]) -> str:
        return "[" + ",".join(f"{v:.8f}" for v in values) + "]"

    @staticmethod
    def _row_to_document(row: dict) -> DocumentInfo:
        created = row.get("created_at")
        created_iso = created.isoformat() if hasattr(created, "isoformat") else str(created or _utc_now_iso())
        summaries = row.get("summaries") or {}
        if isinstance(summaries, str):
            summaries = json.loads(summaries)
        return DocumentInfo(
            id=str(row["id"]),
            user_id=str(row["user_id"]),
            filename=row["filename"],
            file_size_bytes=int(row.get("file_size_bytes", 0)),
            page_count=int(row.get("page_count", 0)),
            chunk_count=int(row.get("chunk_count", 0)),
            file_hash=row.get("file_hash", ""),
            summaries=summaries,
            created_at=created_iso,
        )

    async def verify_user(
        self, bearer_token: str | None
    ) -> tuple[str, str, str, Literal["neon_auth", "local_auth"]]:
        if not bearer_token:
            raise PermissionError("Authentication required. Please sign in or register.")

        if self._jwks_client is not None:
            def _verify_neon_jwt() -> tuple[str, str, str]:
                signing_key = self._jwks_client.get_signing_key_from_jwt(bearer_token)  # type: ignore[union-attr]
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

        uid, email = self._decode_token(bearer_token)

        def _fetch_user() -> dict | None:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    "SELECT id, email, phone, email_verified, phone_verified FROM public.app_users WHERE id = %s",
                    (uid,),
                ).fetchone()

        row = await asyncio.to_thread(_fetch_user)
        if not row or not row["email_verified"] or not row["phone_verified"]:
            raise PermissionError("Account not found or verification incomplete.")
        return uid, row["email"], row["phone"] or "", "local_auth"

    def create_registration_challenge(
        self, email: str, phone: str, password: str
    ) -> tuple[str, str, str]:
        self.ensure_schema()
        norm_email = email.strip().lower()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM public.app_users WHERE email = %s", (norm_email,)
            ).fetchone()
            if existing:
                raise ValueError("An account with this email is already registered.")
            conn.execute(
                "DELETE FROM public.verification_challenges WHERE email = %s AND purpose = 'register'",
                (norm_email,),
            )
            challenge_id = str(uuid.uuid4())
            email_code = self._generate_otp()
            phone_code = self._generate_otp()
            expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
            conn.execute(
                """
                INSERT INTO public.verification_challenges (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts
                ) VALUES (%s, 'register', %s, %s, %s, %s, %s, %s, 0)
                """,
                (
                    challenge_id,
                    norm_email,
                    phone,
                    self._hash_otp(email_code),
                    self._hash_otp(phone_code),
                    self._hash_password(password),
                    expires_at,
                ),
            )
        return challenge_id, email_code, phone_code

    def complete_registration(
        self, challenge_id: str, email_code: str, phone_code: str
    ) -> tuple[str, str, str, str]:
        self.ensure_schema()
        now_ts = int(datetime.now(timezone.utc).timestamp())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM public.verification_challenges WHERE id = %s AND purpose = 'register'",
                (challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired registration session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute("DELETE FROM public.verification_challenges WHERE id = %s", (challenge_id,))
                raise PermissionError("Verification codes expired. Please register again.")
            if int(row["attempts"]) >= 5:
                conn.execute("DELETE FROM public.verification_challenges WHERE id = %s", (challenge_id,))
                raise PermissionError("Too many failed attempts. Please register again.")

            email_ok = hmac.compare_digest(self._hash_otp(email_code), row["email_code_hash"])
            is_email_fallback = row["phone_code_hash"] == "__EMAIL_FALLBACK__"
            phone_ok = True if is_email_fallback else hmac.compare_digest(
                self._hash_otp(phone_code), row["phone_code_hash"]
            )
            if not email_ok or not phone_ok:
                conn.execute(
                    "UPDATE public.verification_challenges SET attempts = attempts + 1 WHERE id = %s",
                    (challenge_id,),
                )
                if not email_ok and not phone_ok:
                    raise PermissionError("Both Email and Phone OTP codes are incorrect.")
                if not email_ok:
                    raise PermissionError("Email verification code is incorrect.")
                raise PermissionError("Phone OTP code is incorrect.")

            user_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO public.app_users (
                    id, email, phone, password_hash, email_verified, phone_verified
                ) VALUES (%s, %s, %s, %s, true, %s)
                """,
                (user_id, row["email"], row["phone"], row["pending_password_hash"], not is_email_fallback),
            )
            conn.execute("DELETE FROM public.verification_challenges WHERE id = %s", (challenge_id,))
        return self._issue_token(user_id, row["email"]), user_id, row["email"], row["phone"]

    def allow_email_fallback_for_registration(self, challenge_id: str) -> None:
        self.ensure_schema()
        with self._connect() as conn:
            conn.execute(
                "UPDATE public.verification_challenges SET phone_code_hash = '__EMAIL_FALLBACK__' WHERE id = %s AND purpose = 'register'",
                (challenge_id,),
            )

    def authenticate_local_user(self, email: str, password: str) -> tuple[str, str, str, str]:
        self.ensure_schema()
        norm_email = email.strip().lower()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, email, phone, password_hash FROM public.app_users WHERE email = %s",
                (norm_email,),
            ).fetchone()
        if not row or not self._verify_password(password, row["password_hash"]):
            raise PermissionError("Invalid email or password.")
        return (
            self._issue_token(row["id"], row["email"]),
            row["id"],
            row["email"],
            row["phone"] or "",
        )

    def create_password_reset_challenge(self, email: str) -> tuple[str, str, str]:
        self.ensure_schema()
        norm_email = email.strip().lower()
        with self._connect() as conn:
            user_row = conn.execute(
                "SELECT id, email FROM public.app_users WHERE email = %s", (norm_email,)
            ).fetchone()
            if not user_row:
                raise LookupError("No registered account found with this email address.")
            conn.execute(
                "DELETE FROM public.verification_challenges WHERE email = %s AND purpose IN ('reset_request', 'reset_verify')",
                (norm_email,),
            )
            challenge_id = str(uuid.uuid4())
            code = self._generate_otp()
            expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
            conn.execute(
                """
                INSERT INTO public.verification_challenges (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts
                ) VALUES (%s, 'reset_request', %s, '', %s, '', '', %s, 0)
                """,
                (challenge_id, norm_email, self._hash_otp(code), expires_at),
            )
        return challenge_id, norm_email, code

    def stage_new_password_with_email_verification(
        self, challenge_id: str, reset_code: str, new_password: str
    ) -> tuple[str, str, str]:
        self.ensure_schema()
        now_ts = int(datetime.now(timezone.utc).timestamp())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM public.verification_challenges WHERE id = %s AND purpose = 'reset_request'",
                (challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired password reset session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute("DELETE FROM public.verification_challenges WHERE id = %s", (challenge_id,))
                raise PermissionError("Reset code expired. Please request a new reset.")
            if int(row["attempts"]) >= 5:
                conn.execute("DELETE FROM public.verification_challenges WHERE id = %s", (challenge_id,))
                raise PermissionError("Too many failed attempts. Please start again.")
            if not hmac.compare_digest(self._hash_otp(reset_code), row["email_code_hash"]):
                conn.execute(
                    "UPDATE public.verification_challenges SET attempts = attempts + 1 WHERE id = %s",
                    (challenge_id,),
                )
                raise PermissionError("Reset code sent to your email is incorrect.")

            verify_id = str(uuid.uuid4())
            verify_code = self._generate_otp()
            expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=10)).timestamp())
            conn.execute("DELETE FROM public.verification_challenges WHERE id = %s", (challenge_id,))
            conn.execute(
                """
                INSERT INTO public.verification_challenges (
                    id, purpose, email, phone, email_code_hash, phone_code_hash,
                    pending_password_hash, expires_at, attempts
                ) VALUES (%s, 'reset_verify', %s, '', %s, '', %s, %s, 0)
                """,
                (
                    verify_id,
                    row["email"],
                    self._hash_otp(verify_code),
                    self._hash_password(new_password),
                    expires_at,
                ),
            )
        return verify_id, row["email"], verify_code

    def confirm_password_reset_verification(
        self, verify_challenge_id: str, verification_code: str
    ) -> str:
        self.ensure_schema()
        now_ts = int(datetime.now(timezone.utc).timestamp())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM public.verification_challenges WHERE id = %s AND purpose = 'reset_verify'",
                (verify_challenge_id,),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid or expired verification session.")
            if int(row["expires_at"]) < now_ts:
                conn.execute(
                    "DELETE FROM public.verification_challenges WHERE id = %s",
                    (verify_challenge_id,),
                )
                raise PermissionError("Verification code expired. Please restart password reset.")
            if int(row["attempts"]) >= 5:
                conn.execute(
                    "DELETE FROM public.verification_challenges WHERE id = %s",
                    (verify_challenge_id,),
                )
                raise PermissionError("Too many failed attempts.")
            if not hmac.compare_digest(self._hash_otp(verification_code), row["email_code_hash"]):
                conn.execute(
                    "UPDATE public.verification_challenges SET attempts = attempts + 1 WHERE id = %s",
                    (verify_challenge_id,),
                )
                raise PermissionError("Email verification code is incorrect.")

            conn.execute(
                "UPDATE public.app_users SET password_hash = %s WHERE email = %s",
                (row["pending_password_hash"], row["email"]),
            )
            conn.execute(
                "DELETE FROM public.verification_challenges WHERE id = %s", (verify_challenge_id,)
            )
        return str(row["email"])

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
        doc_id = document_id or str(uuid.uuid4())
        storage_key = f"{user_id}/{doc_id}.pdf"

        def _persist() -> dict:
            self.ensure_schema()
            stored_pdf_bytes: bytes | None = file_bytes
            if self._s3_client is not None:
                try:
                    self._s3_client.put_object(
                        Bucket=self.settings.neon_storage_bucket,
                        Key=storage_key,
                        Body=file_bytes,
                        ContentType="application/pdf",
                    )
                    stored_pdf_bytes = None
                except Exception as exc:
                    # Fall back to Postgres bytea storage if Object Storage is unreachable/slow.
                    logger.warning("Neon Object Storage upload failed, falling back to Postgres: %s", exc)
                    stored_pdf_bytes = file_bytes

            with self._connect(tx=True) as conn:
                row = conn.execute(
                    """
                    INSERT INTO public.documents (
                        id, user_id, filename, file_size_bytes, page_count,
                        chunk_count, file_hash, storage_key, pdf_data, summaries
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, '{}'::jsonb)
                    RETURNING id, user_id, filename, file_size_bytes, page_count,
                              chunk_count, file_hash, summaries, created_at
                    """,
                    (
                        doc_id,
                        user_id,
                        filename,
                        len(file_bytes),
                        page_count,
                        len(chunks),
                        file_hash,
                        storage_key,
                        stored_pdf_bytes,
                    ),
                ).fetchone()

                # Batch multi-row SimpleQuery INSERT (40 rows/batch) instead of per-chunk executemany
                # so large PDFs complete in 1-3 network round trips instead of hundreds.
                batch_size = 40
                for start in range(0, len(chunks), batch_size):
                    batch = chunks[start : start + batch_size]
                    placeholders = ", ".join("(%s, %s, %s, %s, %s, %s::vector(768))" for _ in batch)
                    params: list[Any] = []
                    for ch in batch:
                        params.extend(
                            [
                                doc_id,
                                user_id,
                                ch.page_number,
                                ch.chunk_index,
                                ch.content,
                                self._vector_literal(ch.embedding),
                            ]
                        )
                    conn.execute(
                        f"""
                        INSERT INTO public.document_chunks (
                            document_id, user_id, page_number, chunk_index, content, embedding
                        ) VALUES {placeholders}
                        """,
                        tuple(params),
                    )
            assert row is not None
            return row

        row = await asyncio.to_thread(_persist)
        return self._row_to_document(row)

    async def list_documents(self, user_id: str) -> list[DocumentInfo]:
        def _query() -> list[dict]:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    """
                    SELECT id, user_id, filename, file_size_bytes, page_count,
                           chunk_count, file_hash, summaries, created_at
                    FROM public.documents
                    WHERE user_id = %s
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                ).fetchall()

        rows = await asyncio.to_thread(_query)
        return [self._row_to_document(r) for r in rows]

    async def get_document(self, user_id: str, document_id: str) -> DocumentInfo | None:
        def _query() -> dict | None:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    """
                    SELECT id, user_id, filename, file_size_bytes, page_count,
                           chunk_count, file_hash, summaries, created_at
                    FROM public.documents
                    WHERE id = %s AND user_id = %s
                    """,
                    (document_id, user_id),
                ).fetchone()

        row = await asyncio.to_thread(_query)
        return self._row_to_document(row) if row else None

    async def get_document_file(self, user_id: str, document_id: str) -> tuple[str, bytes] | None:
        def _fetch() -> tuple[str, bytes] | None:
            self.ensure_schema()
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT filename, storage_key, pdf_data FROM public.documents WHERE id = %s AND user_id = %s",
                    (document_id, user_id),
                ).fetchone()
            if not row:
                return None
            if row["pdf_data"] is not None:
                return row["filename"], bytes(row["pdf_data"])
            if self._s3_client is not None and row["storage_key"]:
                obj = self._s3_client.get_object(
                    Bucket=self.settings.neon_storage_bucket,
                    Key=row["storage_key"],
                )
                return row["filename"], obj["Body"].read()
            return None

        return await asyncio.to_thread(_fetch)

    async def delete_document(self, user_id: str, document_id: str) -> bool:
        def _delete() -> bool:
            self.ensure_schema()
            with self._connect() as conn:
                row = conn.execute(
                    "DELETE FROM public.documents WHERE id = %s AND user_id = %s RETURNING storage_key",
                    (document_id, user_id),
                ).fetchone()
            if not row:
                return False
            if self._s3_client is not None and row.get("storage_key"):
                try:
                    self._s3_client.delete_object(
                        Bucket=self.settings.neon_storage_bucket,
                        Key=row["storage_key"],
                    )
                except Exception:
                    pass
            return True

        return await asyncio.to_thread(_delete)

    async def get_document_chunks(self, user_id: str, document_id: str) -> list[dict]:
        def _query() -> list[dict]:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    """
                    SELECT c.id::text, c.document_id::text, d.filename,
                           c.page_number, c.chunk_index, c.content
                    FROM public.document_chunks c
                    JOIN public.documents d ON d.id = c.document_id
                    WHERE c.user_id = %s AND c.document_id = %s
                    ORDER BY c.chunk_index ASC
                    """,
                    (user_id, document_id),
                ).fetchall()

        return await asyncio.to_thread(_query)

    async def save_summary(
        self, user_id: str, document_id: str, mode: str, content: str
    ) -> None:
        def _update() -> None:
            self.ensure_schema()
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT summaries FROM public.documents WHERE id = %s AND user_id = %s",
                    (document_id, user_id),
                ).fetchone()
                if not row:
                    return
                summaries = row["summaries"] or {}
                if isinstance(summaries, str):
                    summaries = json.loads(summaries)
                summaries[mode] = content
                conn.execute(
                    "UPDATE public.documents SET summaries = %s::jsonb WHERE id = %s AND user_id = %s",
                    (json.dumps(summaries), document_id, user_id),
                )

        await asyncio.to_thread(_update)

    async def search_chunks_hybrid(
        self,
        user_id: str,
        query: str,
        query_embedding: list[float],
        document_id: str | None = None,
        top_k: int = 5,
    ) -> list[SourceCitation]:
        vec_lit = self._vector_literal(query_embedding)

        def _search() -> list[dict]:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    """
                    SELECT m.id::text, m.document_id::text, d.filename,
                           m.page_number, m.chunk_index, m.content,
                           m.semantic_score, m.keyword_score, m.hybrid_score
                    FROM public.match_chunks_hybrid(%s, %s::vector(768), %s, %s, %s, 60) m
                    JOIN public.documents d ON d.id = m.document_id
                    ORDER BY m.hybrid_score DESC
                    """,
                    (query, vec_lit, user_id, document_id, top_k),
                ).fetchall()

        rows = await asyncio.to_thread(_search)
        results: list[SourceCitation] = []
        for row in rows:
            content = row["content"]
            snippet = content if len(content) <= 320 else f"{content[:317].rstrip()}..."
            results.append(
                SourceCitation(
                    chunk_id=str(row["id"]),
                    document_id=str(row["document_id"]),
                    filename=row["filename"],
                    page_number=int(row["page_number"]),
                    chunk_index=int(row["chunk_index"]),
                    snippet=snippet,
                    full_text=content,
                    semantic_score=round(float(row["semantic_score"]), 4),
                    keyword_score=round(float(row["keyword_score"]), 4),
                    hybrid_score=round(float(row["hybrid_score"]), 6),
                )
            )
        return results

    async def add_chat_message(
        self,
        user_id: str,
        document_id: str,
        role: Literal["user", "assistant"],
        content: str,
        sources: list[SourceCitation] | None = None,
    ) -> ChatMessageOut:
        serialized_sources = [src.model_dump() for src in (sources or [])]

        def _insert() -> dict:
            self.ensure_schema()
            with self._connect() as conn:
                row = conn.execute(
                    """
                    INSERT INTO public.chat_messages (
                        document_id, user_id, role, content, sources
                    ) VALUES (%s, %s, %s, %s, %s::jsonb)
                    RETURNING id::text, document_id::text, role, content, sources, created_at
                    """,
                    (document_id, user_id, role, content, json.dumps(serialized_sources)),
                ).fetchone()
            assert row is not None
            return row

        row = await asyncio.to_thread(_insert)
        created = row["created_at"]
        return ChatMessageOut(
            id=row["id"],
            document_id=row["document_id"],
            role=row["role"],
            content=row["content"],
            sources=sources or [],
            created_at=created.isoformat() if hasattr(created, "isoformat") else str(created),
        )

    async def list_chat_messages(
        self, user_id: str, document_id: str, limit: int = 40
    ) -> list[ChatMessageOut]:
        def _query() -> list[dict]:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    """
                    SELECT id::text, document_id::text, role, content, sources, created_at
                    FROM public.chat_messages
                    WHERE user_id = %s AND document_id = %s
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (user_id, document_id, limit),
                ).fetchall()

        rows = await asyncio.to_thread(_query)
        out: list[ChatMessageOut] = []
        for row in rows:
            raw_sources = row["sources"] or []
            if isinstance(raw_sources, str):
                raw_sources = json.loads(raw_sources)
            created = row["created_at"]
            out.append(
                ChatMessageOut(
                    id=row["id"],
                    document_id=row["document_id"],
                    role=row["role"],
                    content=row["content"],
                    sources=[SourceCitation(**s) for s in raw_sources],
                    created_at=created.isoformat() if hasattr(created, "isoformat") else str(created),
                )
            )
        return out

    async def clear_chat_messages(self, user_id: str, document_id: str) -> int:
        def _delete() -> int:
            self.ensure_schema()
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM public.chat_messages WHERE user_id = %s AND document_id = %s",
                    (user_id, document_id),
                )
                return cur.rowcount or 0

        return await asyncio.to_thread(_delete)

    async def get_usage(self, user_id: str) -> UsageStats:
        today = _today_str()

        def _query() -> dict | None:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    "SELECT uploads_count, queries_count FROM public.daily_usage WHERE user_id = %s AND usage_date = %s",
                    (user_id, today),
                ).fetchone()

        row = await asyncio.to_thread(_query)
        return UsageStats(
            date=today,
            uploads_used=int(row["uploads_count"]) if row else 0,
            uploads_limit=self.settings.free_daily_upload_limit,
            queries_used=int(row["queries_count"]) if row else 0,
            queries_limit=self.settings.free_daily_query_limit,
        )

    async def increment_usage(
        self, user_id: str, kind: Literal["upload", "query"]
    ) -> UsageStats:
        today = _today_str()
        col = "uploads_count" if kind == "upload" else "queries_count"

        def _upsert() -> None:
            self.ensure_schema()
            with self._connect() as conn:
                conn.execute(
                    f"""
                    INSERT INTO public.daily_usage (user_id, usage_date, uploads_count, queries_count)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (user_id, usage_date)
                    DO UPDATE SET {col} = public.daily_usage.{col} + 1
                    """,
                    (user_id, today, 1 if kind == "upload" else 0, 1 if kind == "query" else 0),
                )

        await asyncio.to_thread(_upsert)
        return await self.get_usage(user_id)

    async def get_workspace_snapshot(self, user_id: str) -> tuple[UsageStats, list[DocumentInfo]]:
        today = _today_str()

        def _query() -> dict | None:
            self.ensure_schema()
            with self._connect() as conn:
                return conn.execute(
                    """
                    SELECT
                        COALESCE(
                            (
                                SELECT json_build_object(
                                    'uploads_count', uploads_count,
                                    'queries_count', queries_count
                                )
                                FROM public.daily_usage
                                WHERE user_id = %s AND usage_date = %s
                            ),
                            '{"uploads_count": 0, "queries_count": 0}'::json
                        ) AS usage_json,
                        COALESCE(
                            (
                                SELECT json_agg(doc_row)
                                FROM (
                                    SELECT id::text AS id, user_id, filename, file_size_bytes, page_count,
                                           chunk_count, file_hash, summaries, created_at
                                    FROM public.documents
                                    WHERE user_id = %s
                                    ORDER BY created_at DESC
                                ) doc_row
                            ),
                            '[]'::json
                        ) AS docs_json
                    """,
                    (user_id, today, user_id),
                ).fetchone()

        row = await asyncio.to_thread(_query)
        usage_raw = (row or {}).get("usage_json") or {}
        if isinstance(usage_raw, str):
            usage_raw = json.loads(usage_raw)
        docs_raw = (row or {}).get("docs_json") or []
        if isinstance(docs_raw, str):
            docs_raw = json.loads(docs_raw)
        usage = UsageStats(
            date=today,
            uploads_used=int(usage_raw.get("uploads_count", 0)),
            uploads_limit=self.settings.free_daily_upload_limit,
            queries_used=int(usage_raw.get("queries_count", 0)),
            queries_limit=self.settings.free_daily_query_limit,
        )
        return usage, [self._row_to_document(r) for r in docs_raw]

    async def delete_user_account(self, user_id: str) -> int:
        def _delete() -> int:
            self.ensure_schema()
            with self._connect(tx=True) as conn:
                docs = conn.execute(
                    "SELECT id, storage_key FROM public.documents WHERE user_id = %s",
                    (user_id,),
                ).fetchall()
                user_row = conn.execute(
                    "SELECT email FROM public.app_users WHERE id = %s",
                    (user_id,),
                ).fetchone()
                conn.execute("DELETE FROM public.documents WHERE user_id = %s", (user_id,))
                conn.execute("DELETE FROM public.daily_usage WHERE user_id = %s", (user_id,))
                conn.execute("DELETE FROM public.app_users WHERE id = %s", (user_id,))
                if user_row and user_row.get("email"):
                    conn.execute(
                        "DELETE FROM public.verification_challenges WHERE email = %s",
                        (user_row["email"],),
                    )
            with self._connect() as auth_conn:
                for neon_auth_sql in (
                    "DELETE FROM neon_auth.session WHERE \"userId\" = %s",
                    "DELETE FROM neon_auth.account WHERE \"userId\" = %s",
                    "DELETE FROM neon_auth.\"user\" WHERE id = %s",
                ):
                    try:
                        auth_conn.execute(neon_auth_sql, (user_id,))
                    except Exception:
                        pass

            if self._s3_client is not None:
                for doc in docs:
                    key = doc.get("storage_key")
                    if key:
                        try:
                            self._s3_client.delete_object(
                                Bucket=self.settings.neon_storage_bucket,
                                Key=key,
                            )
                        except Exception:
                            pass
            return len(docs)

        return await asyncio.to_thread(_delete)


def create_store(settings: Settings) -> BaseStore:
    """Instantiate configured persistence backend."""
    if settings.is_neon_enabled:
        return NeonPostgresStore(settings)
    return LocalSQLiteStore(settings)
