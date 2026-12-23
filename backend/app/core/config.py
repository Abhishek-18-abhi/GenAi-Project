"""Runtime settings. No implicit access to parent project secrets."""

import os
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

root = Path(__file__).resolve().parents[3]
local = Path(os.getenv("LOCALAPPDATA", root)) / "DocuMindAI"


class Settings(BaseSettings):
    """Load backend-only configuration."""

    model_config = SettingsConfigDict(
        env_file=(local / ".env", root / ".env.local", root / ".env"), extra="ignore"
    )
    neon_auth_base_url: str = ""
    auth_origin: str = "http://localhost:8502"
    database_url: SecretStr
    jwt_secret: SecretStr = Field(min_length=32)
    origins: str = "http://localhost:8502,http://127.0.0.1:8502"
    storage: Path = local / "storage"
    llm_provider: str = "openai"
    llm_model: str = ""
    ai_gateway_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    razorpay_key_id: str = ""
    razorpay_key_secret: SecretStr = SecretStr("")
    razorpay_webhook_secret: SecretStr = SecretStr("")
    razorpay_plan_id: str = ""
    usd_per_million_tokens: float = Field(default=0, ge=0, allow_inf_nan=False)
    global_monthly_cents: int = Field(default=2500, ge=0)
    global_monthly_tokens: int = Field(default=10_000_000, ge=0)
    billing_enabled: bool = False
    razorpay_amount_minor: int = 0
    razorpay_currency: str = "INR"
    min_similarity: float = Field(default=0.48, ge=0, le=1)
    min_relevance: float = Field(default=0.53, ge=0, le=1)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_backend: str = "sentence-transformers"


settings = Settings()
