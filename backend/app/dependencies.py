"""Shared FastAPI dependencies for configuration, store, AI client, and auth."""

from dataclasses import dataclass
from functools import lru_cache
import hmac
from typing import Annotated, Literal

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import get_settings
from app.services.llm_provider import BaseLLMProvider, create_llm_provider
from app.services.store import BaseStore, create_store

SESSION_COOKIE_NAME = "paperlens_session"
CSRF_COOKIE_NAME = "paperlens_csrf"
HAS_SESSION_COOKIE_NAME = "paperlens_has_session"


@lru_cache
def _get_cached_store() -> BaseStore:
    return create_store(get_settings())


@lru_cache(maxsize=1)
def _get_cached_ai_client() -> BaseLLMProvider:
    return create_llm_provider(get_settings())


def get_store() -> BaseStore:
    """Return singleton repository instance."""
    return _get_cached_store()


def get_ai_client() -> BaseLLMProvider:
    """Return server-configured LLM provider (owner API key only)."""
    return _get_cached_ai_client()


@dataclass(frozen=True)
class AuthenticatedUser:
    """Resolved request identity."""

    id: str
    email: str
    phone: str
    mode: Literal["neon_auth", "local_auth"]


async def get_current_user(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    store: BaseStore = Depends(get_store),
) -> AuthenticatedUser:
    """Authenticate caller via Bearer JWT or HttpOnly SameSite session cookie (+ CSRF on writes)."""
    token: str | None = None
    via_cookie = False
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif SESSION_COOKIE_NAME in request.cookies:
        token = request.cookies.get(SESSION_COOKIE_NAME, "").strip() or None
        via_cookie = token is not None

    if via_cookie and request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME, "")
        if not csrf_cookie or not x_csrf_token or not hmac.compare_digest(csrf_cookie, x_csrf_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid or missing CSRF token.",
            )

    try:
        user_id, email, phone, mode = await store.verify_user(token)
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    return AuthenticatedUser(id=user_id, email=email, phone=phone, mode=mode)
