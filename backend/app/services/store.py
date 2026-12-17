"""Persistence facade composing modular SQLite and Neon Postgres repositories."""

import asyncio
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
import jwt

from app.config import Settings, resolve_hmac_secret
from app.services.repositories import (
    BaseStore,
    PgAccountDeleteMixin,
    PgChunksRepoMixin,
    PgDocumentsRepoMixin,
    FeaturesRepoMixin,
    SharedChatRepoMixin,
    SharedUsageSecurityRepoMixin,
    SharedUsersRepoMixin,
    SQLiteAccountDeleteMixin,
    SQLiteChunksRepoMixin,
    SQLiteDocumentsRepoMixin,
    _AuthHelperMixin,
    _LEGACY_PBKDF2_ITERATIONS,
    _PBKDF2_ITERATIONS,
    _PgConnectionPool,
    _PgConnectionWrapper,
    _PgResultCursor,
    _load_or_create_auth_secret,
    _open_raw_pg8000,
    _split_sql_statements,
    connect_pg8000,
    sanitize_sql_params,
    validate_sql_params,
)

logger = logging.getLogger(__name__)


class _SQLiteConnectionWrapper:
    """Context manager guaranteeing commit/rollback AND immediate close on exit across worker threads."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        return self._conn.execute(sql, params)

    def executemany(self, sql: str, seq_of_params: list[tuple]) -> sqlite3.Cursor:
        return self._conn.executemany(sql, seq_of_params)

    def executescript(self, sql: str) -> sqlite3.Cursor:
        return self._conn.executescript(sql)

    def __enter__(self) -> "_SQLiteConnectionWrapper":
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        try:
            self._conn.__exit__(exc_type, exc_val, exc_tb)  # type: ignore[arg-type]
        finally:
            self._conn.close()


class LocalSQLiteStore(
    SharedUsersRepoMixin,
    SQLiteDocumentsRepoMixin,
    SQLiteChunksRepoMixin,
    SharedChatRepoMixin,
    SharedUsageSecurityRepoMixin,
    SQLiteAccountDeleteMixin,
    FeaturesRepoMixin,
    BaseStore,
):
    """Zero-config SQLite + filesystem store executed cleanly off the asyncio event loop."""

    backend_name = "local_sqlite"
    _ph = "?"
    _tbl_prefix = ""
    _users_table = "local_users"
    _bool_true = "1"
    _bool_false = "0"
    _summaries_col = "summaries_json"
    _chat_sources_col = "sources_json"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db_path = settings.data_dir / "documind.db"
        self.uploads_dir = settings.uploads_dir
        self._auth_secret = resolve_hmac_secret(settings)
        self._init_schema()

    def _connect(self) -> _SQLiteConnectionWrapper:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        return _SQLiteConnectionWrapper(conn)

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

                CREATE TABLE IF NOT EXISTS rate_limits (
                    bucket_key TEXT PRIMARY KEY,
                    window_start INTEGER NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS login_attempts (
                    email_key TEXT PRIMARY KEY,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    locked_until INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS embedding_cache (
                    file_hash TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    chunk_size INTEGER NOT NULL,
                    chunk_overlap INTEGER NOT NULL,
                    chunks_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (file_hash, model_name, chunk_size, chunk_overlap)
                );

                CREATE TABLE IF NOT EXISTS ingest_jobs (
                    job_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '',
                    cache_hit INTEGER NOT NULL DEFAULT 0,
                    document_json TEXT,
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_local_ingest_user
                    ON ingest_jobs (user_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS answer_feedback (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    rating TEXT NOT NULL,
                    comment TEXT NOT NULL DEFAULT '',
                    question TEXT NOT NULL DEFAULT '',
                    answer_excerpt TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE (user_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS collections (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL DEFAULT '#6366f1',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS document_collections (
                    document_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    collection_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS share_links (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    include_summary INTEGER NOT NULL DEFAULT 1,
                    include_chat INTEGER NOT NULL DEFAULT 1,
                    summary_mode TEXT NOT NULL DEFAULT 'executive',
                    expires_at INTEGER NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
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


class NeonPostgresStore(
    SharedUsersRepoMixin,
    PgDocumentsRepoMixin,
    PgChunksRepoMixin,
    SharedChatRepoMixin,
    SharedUsageSecurityRepoMixin,
    PgAccountDeleteMixin,
    FeaturesRepoMixin,
    BaseStore,
):
    """Cloud SaaS persistence backed by Neon Lakebase Postgres (pgvector), Neon Auth, and S3."""

    backend_name = "neon_postgres"
    _ph = "%s"
    _tbl_prefix = "public."
    _users_table = "public.app_users"
    _bool_true = "true"
    _bool_false = "false"
    _summaries_col = "summaries"
    _chat_sources_col = "sources"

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
        self._pool = _PgConnectionPool(self.pooled_dsn, autocommit=False)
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
        return _PgConnectionWrapper(raw_conn, manage_tx=True, pool=self._pool, from_pool=reused)

    def _connect_rw(self) -> _PgConnectionWrapper:
        return self._connect(tx=True)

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
                        to_regclass('public.rate_limits') AS rl_tbl,
                        to_regclass('public.login_attempts') AS lock_tbl,
                        to_regclass('public.embedding_cache') AS cache_tbl,
                        to_regclass('public.ingest_jobs') AS jobs_tbl,
                        to_regclass('public.answer_feedback') AS fb_tbl,
                        to_regclass('public.collections') AS cols_tbl,
                        to_regclass('public.share_links') AS shares_tbl,
                        to_regproc('public.match_chunks_hybrid') AS hybrid_fn
                    """
                ).fetchone()
            if (
                existing
                and existing.get("docs_tbl")
                and existing.get("rl_tbl")
                and existing.get("lock_tbl")
                and existing.get("cache_tbl")
                and existing.get("jobs_tbl")
                and existing.get("fb_tbl")
                and existing.get("cols_tbl")
                and existing.get("shares_tbl")
                and existing.get("hybrid_fn")
            ):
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

    async def _run_db(self, fn, *args, **kwargs):
        return await asyncio.to_thread(self._run_sync, fn, *args, **kwargs)


def create_store(settings: Settings) -> BaseStore:
    """Instantiate configured persistence backend."""
    if settings.is_neon_enabled:
        return NeonPostgresStore(settings)
    return LocalSQLiteStore(settings)


__all__ = [
    "BaseStore",
    "LocalSQLiteStore",
    "NeonPostgresStore",
    "create_store",
    "connect_pg8000",
    "sanitize_sql_params",
    "validate_sql_params",
    "_AuthHelperMixin",
    "_PBKDF2_ITERATIONS",
    "_LEGACY_PBKDF2_ITERATIONS",
    "_load_or_create_auth_secret",
    "_PgConnectionPool",
    "_PgConnectionWrapper",
    "_PgResultCursor",
    "_open_raw_pg8000",
    "_split_sql_statements",
]
