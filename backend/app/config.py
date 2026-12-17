"""Application configuration loaded from environment variables."""

from functools import lru_cache
import hashlib
import os
from pathlib import Path
import secrets
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ROOT_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime settings for PaperLens backend."""

    model_config = SettingsConfigDict(
        env_file=(
            str(_ROOT_DIR / ".env"),
            str(_ROOT_DIR / ".env.local"),
            str(_BACKEND_DIR / ".env"),
            ".env",
            ".env.local",
        ),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    app_name: str = "PaperLens"
    app_version: str = "1.0.0"

    # Gemini API configuration & resilience settings
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dimension: int = 768
    gemini_request_timeout_seconds: float = 35.0
    gemini_circuit_failure_threshold: int = 4
    gemini_circuit_cooldown_seconds: float = 60.0
    map_reduce_concurrency: int = 4

    # Selectable LLM Provider Abstraction ("gemini" | "claude" | "ollama")
    llm_provider: Literal["gemini", "claude", "ollama"] = "gemini"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    ollama_embedding_model: str = "nomic-embed-text"

    # Neon Lakebase Postgres + Neon Auth + Neon Realtime + Neon Object Storage
    database_url: str = ""
    database_url_unpooled: str = ""
    neon_branch: str = ""
    neon_branch_id: str = ""
    neon_auth_base_url: str = ""
    neon_auth_jwks_url: str = ""
    neon_realtime_url: str = ""
    neon_realtime_secret: str = ""
    neon_realtime_db: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    aws_endpoint_url_s3: str = ""
    aws_region: str = "ap-southeast-1"
    neon_storage_bucket: str = "pdfs"

    # Storage mode: 'auto' chooses neon if DATABASE_URL is configured, else local sqlite
    storage_mode: Literal["auto", "local", "neon"] = "auto"
    app_env: Literal["development", "production", "test"] = "development"
    app_secret: str = ""

    # Local persistence paths (automatically routed to /tmp on Vercel read-only lambdas)
    data_dir: Path = (
        Path("/tmp/documind_data")
        if os.environ.get("VERCEL")
        else Path(__file__).resolve().parents[1] / "data"
    )
    uploads_dir: Path = (
        Path("/tmp/documind_uploads")
        if os.environ.get("VERCEL")
        else Path(__file__).resolve().parents[1] / "uploads"
    )

    # SaaS Free Plan Limits & Security Thresholds
    free_daily_upload_limit: int = 10
    free_daily_query_limit: int = 100
    max_pdf_size_mb: int = 25
    max_pdf_pages: int = 150
    rate_limit_window_seconds: int = 60
    rate_limit_auth_max: int = 12
    rate_limit_otp_max: int = 15
    rate_limit_upload_max: int = 10
    rate_limit_ask_max: int = 30
    login_max_failures: int = 5
    login_lockout_seconds: int = 900
    trust_proxy_headers: bool = True

    # Email (SMTP) & Real SMS OTP delivery
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    twilio_verify_service_sid: str = ""
    default_phone_country_code: str = "+91"
    fast2sms_api_key: str = ""
    sms_webhook_url: str = ""
    dev_otp_preview: bool = False

    # Chunking, ingestion, & RAG quality parameters
    chunk_size: int = 900
    chunk_overlap: int = 160
    retrieval_top_k: int = 5
    rag_query_rewrite_enabled: bool = True
    rag_rerank_mode: Literal["none", "lexical_cross", "llm"] = "lexical_cross"
    rag_rerank_pool_k: int = 20
    rag_mmr_enabled: bool = True
    rag_mmr_lambda: float = 0.72
    rag_neighbor_window: int = 1
    rag_min_semantic_score: float = 0.16
    rag_verify_citations: bool = True
    rag_ocr_enabled: bool = True
    rag_table_extraction_enabled: bool = True

    # CORS
    cors_origins: str = (
        "http://localhost:8000,http://127.0.0.1:8000,http://localhost:3000,http://127.0.0.1:3000"
    )

    @property
    def is_neon_enabled(self) -> bool:
        """Return True when Neon Lakebase Postgres should be used."""
        if self.storage_mode == "local":
            return False
        has_db = bool(self.database_url.strip() or self.database_url_unpooled.strip())
        if self.storage_mode == "neon":
            return has_db
        return has_db

    @property
    def is_neon_auth_enabled(self) -> bool:
        """Return True when Managed Neon Auth (Better Auth JWKS) is configured."""
        return self.storage_mode != "local" and bool(self.neon_auth_jwks_url.strip())

    @property
    def is_object_storage_enabled(self) -> bool:
        """Return True when Neon S3-compatible Object Storage credentials exist."""
        return bool(
            self.aws_access_key_id.strip()
            and self.aws_secret_access_key.strip()
            and self.aws_endpoint_url_s3.strip()
        )

    @property
    def is_neon_realtime_enabled(self) -> bool:
        """Return True when Neon Realtime WebSocket URL and secret are configured."""
        return bool(
            self.is_neon_enabled
            and self.neon_realtime_url.strip()
            and self.neon_realtime_secret.strip()
        )

    @property
    def resolved_realtime_db(self) -> str:
        """Resolve Postgres database name for Neon Realtime capability sealing."""
        if self.neon_realtime_db.strip():
            return self.neon_realtime_db.strip()
        dsn = self.database_url.strip() or self.database_url_unpooled.strip()
        if dsn:
            from urllib.parse import unquote, urlparse

            db_name = unquote((urlparse(dsn).path or "/neondb").lstrip("/"))
            if db_name:
                return db_name
        return "neondb"

    @property
    def is_sms_configured(self) -> bool:
        """Return True when a real SMS OTP gateway (Twilio, Fast2SMS, or webhook) is configured."""
        has_twilio = bool(
            self.twilio_account_sid.strip()
            and self.twilio_auth_token.strip()
            and (self.twilio_from_number.strip() or self.twilio_verify_service_sid.strip())
        )
        return has_twilio or bool(self.fast2sms_api_key.strip() or self.sms_webhook_url.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    settings = Settings()
    if os.environ.get("VERCEL"):
        if not str(settings.data_dir).startswith("/tmp"):
            settings.data_dir = Path("/tmp/documind_data")
        if not str(settings.uploads_dir).startswith("/tmp"):
            settings.uploads_dir = Path("/tmp/documind_uploads")
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        settings.data_dir = Path("/tmp/documind_data")
        settings.uploads_dir = Path("/tmp/documind_uploads")
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    return settings


def is_production_env(settings: Settings) -> bool:
    """Return True when running in a deployed/production environment."""
    return bool(os.environ.get("VERCEL") or settings.app_env == "production")


def validate_startup_config(settings: Settings) -> None:
    """Fail fast at startup if production security invariants are violated."""
    if is_production_env(settings):
        if settings.dev_otp_preview:
            raise RuntimeError("DEV_OTP_PREVIEW=true is strictly forbidden in production.")
        if not settings.app_secret.strip():
            raise RuntimeError("APP_SECRET must be explicitly configured in production.")


def resolve_hmac_secret(settings: Settings) -> bytes:
    """Return an explicit HMAC signing secret (refuses secret derivation in production)."""
    explicit = settings.app_secret.strip()
    if explicit:
        return hashlib.sha256(explicit.encode("utf-8")).digest()

    if is_production_env(settings):
        raise RuntimeError(
            "APP_SECRET is required in production and cannot be derived from other secrets."
        )

    secret_path = settings.data_dir / ".auth_secret"
    if secret_path.exists():
        return secret_path.read_text(encoding="utf-8").strip().encode("utf-8")
    secret = secrets.token_hex(32)
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.write_text(secret, encoding="utf-8")
    return secret.encode("utf-8")
