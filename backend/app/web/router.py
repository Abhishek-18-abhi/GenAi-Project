"""FastAPI router serving pure Python SaaS web pages."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse

from app.config import Settings, get_settings
from app.dependencies import get_store
from app.services.notifier import is_twilio_verify_enabled
from app.services.store import BaseStore
from app.web.pages import render_app_shell, render_login_page, render_shared_page

router = APIRouter(include_in_schema=False)


@router.get("/", response_class=HTMLResponse)
async def home_page(settings: Settings = Depends(get_settings)) -> HTMLResponse:
    """Serve the SaaS Landing / Authenticated Workspace UI cleanly from Python."""
    return HTMLResponse(
        content=render_app_shell(
            app_name=settings.app_name,
            neon_auth_enabled=settings.is_neon_auth_enabled,
            twilio_sms_enabled=is_twilio_verify_enabled(settings),
            force_workspace=False,
        )
    )


@router.get("/workspace", response_class=HTMLResponse)
async def workspace_page(settings: Settings = Depends(get_settings)) -> HTMLResponse:
    """Serve the authenticated Workspace shell (redirects to /login if unauthenticated)."""
    return HTMLResponse(
        content=render_app_shell(
            app_name=settings.app_name,
            neon_auth_enabled=settings.is_neon_auth_enabled,
            twilio_sms_enabled=is_twilio_verify_enabled(settings),
            force_workspace=True,
        )
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(
    mode: str = Query(default="login"),
    settings: Settings = Depends(get_settings),
) -> HTMLResponse:
    """Serve Login / Registration / OTP / Forgot-Password page from Python."""
    return HTMLResponse(
        content=render_login_page(
            app_name=settings.app_name,
            neon_auth_enabled=settings.is_neon_auth_enabled,
            twilio_sms_enabled=is_twilio_verify_enabled(settings),
            initial_mode=mode,
        )
    )


@router.get("/share/{token}", response_class=HTMLResponse)
async def shared_document_page(
    token: str,
    settings: Settings = Depends(get_settings),
    store: BaseStore = Depends(get_store),
) -> HTMLResponse:
    """Public read-only HTML view for a shared summary and/or Q&A transcript."""
    view = await store.get_shared_document(token)
    if not view:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shared link is invalid, expired, or revoked.",
        )
    return HTMLResponse(content=render_shared_page(app_name=settings.app_name, shared=view))
