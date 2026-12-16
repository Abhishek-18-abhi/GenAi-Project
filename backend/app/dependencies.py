"""Shared FastAPI dependencies for configuration, store, AI client, and auth."""

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings
from app.services.llm_client import GeminiAIClient
from app.services.store import BaseStore, create_store


@lru_cache
def _get_cached_store() -> BaseStore:
    return create_store(get_settings())


@lru_cache(maxsize=1)
def _get_cached_ai_client() -> GeminiAIClient:
    return GeminiAIClient(get_settings())


def get_store() -> BaseStore:
    """Return singleton repository instance."""
    return _get_cached_store()


def get_ai_client() -> GeminiAIClient:
    """Return server-configured Gemini AI client (owner API key only)."""
    return _get_cached_ai_client()


@dataclass(frozen=True)
class AuthenticatedUser:
    """Resolved request identity."""

    id: str
    email: str
    phone: str
    mode: Literal["neon_auth", "local_auth"]


async def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
    store: BaseStore = Depends(get_store),
) -> AuthenticatedUser:
    """Authenticate caller strictly via Bearer JWT (no anonymous/guest access)."""
    token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    try:
        user_id, email, phone, mode = await store.verify_user(token)
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    return AuthenticatedUser(id=user_id, email=email, phone=phone, mode=mode)
