"""PaperLens FastAPI application entrypoint."""

from contextlib import asynccontextmanager
import logging
from pathlib import Path
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings, is_production_env, validate_startup_config
from app.dependencies import get_ai_client
from app.routers import auth, documents, features, health, realtime
from app.web.router import router as web_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _app_lifespan(fastapi_app: FastAPI):
    fastapi_app.state.ingest_tasks = set()
    ai_client = get_ai_client()
    if ai_client.is_configured:
        report = await ai_client.validate_models()
        fastapi_app.state.model_health = report
        if not report.get("valid"):
            logger.warning("Gemini startup model validation flagged issues: %s", report.get("issues"))
    else:
        fastapi_app.state.model_health = {"checked": False, "status": "unconfigured", "issues": []}
    yield
    tasks = list(getattr(fastapi_app.state, "ingest_tasks", set()))
    for task in tasks:
        if not task.done():
            task.cancel()


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()
    validate_startup_config(settings)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="AI-Based PDF Summarization & Hybrid RAG Question Answering SaaS API",
        lifespan=_app_lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_and_request_id_middleware(request: Request, call_next):
        request_id = uuid.uuid4().hex[:12]
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(self), camera=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "frame-src 'self' blob:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none'"
        )
        if is_production_env(settings):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:12]
        logger.exception(
            "Unhandled backend error [request_id=%s] %s %s",
            request_id,
            request.method,
            request.url.path,
        )
        headers: dict[str, str] = {"X-Request-ID": request_id}
        origin = request.headers.get("origin")
        if origin and ("*" in settings.cors_origin_list or origin in settings.cors_origin_list):
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers["Vary"] = "Origin"
        return JSONResponse(
            status_code=500,
            content={
                "detail": f"An internal server error occurred. Reference ID: {request_id}",
                "request_id": request_id,
            },
            headers=headers,
        )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(documents.router)
    app.include_router(features.router)
    app.include_router(realtime.router)
    app.include_router(web_router)

    static_dir = Path(__file__).resolve().parent / "web" / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    return app


app = create_app()
