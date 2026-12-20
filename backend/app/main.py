"""DocuMind REST API."""

import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from starlette.exceptions import HTTPException

from .api.v1 import admin, auth, billing, chat, documents, summaries
from .core.config import settings
from .core.database import db
from .llm.factory import gateway_token

app = FastAPI(title="DocuMind AI", version="1.0")
logger = logging.getLogger("uvicorn.error")
app.state.limiter = Limiter(key_func=get_remote_address, default_limits=["90/minute"])
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins.split(","),
    allow_methods=["GET", "POST", "DELETE", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
)


def failure(request: Request, status: int, message: str) -> JSONResponse:
    return JSONResponse(
        {"detail": message, "request_id": request.state.request_id}, status_code=status
    )


@app.exception_handler(HTTPException)
async def problem(request: Request, error: HTTPException) -> JSONResponse:
    return failure(request, error.status_code, str(error.detail))


@app.exception_handler(RequestValidationError)
async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
    item = error.errors()[0]
    return failure(request, 422, str(item["loc"][-1]) + " " + item["msg"])


@app.exception_handler(RateLimitExceeded)
def limited(request: Request, error: RateLimitExceeded) -> JSONResponse:
    return failure(request, 429, "Too many requests. Try again in a minute.")


@app.middleware("http")
async def trace(request: Request, call_next):
    request.state.request_id = str(uuid4())
    gateway_token.set(request.headers.get("x-vercel-oidc-token", ""))
    start = time.monotonic()
    try:
        response = await call_next(request)
    except Exception as exc:  # noqa: BLE001 - never send internal errors to clients
        logger.error("%s exception %s", request.state.request_id, type(exc).__name__)
        response = failure(request, 500, "Request failed. Please retry.")
    response.headers["X-Request-ID"] = request.state.request_id
    logger.info(
        "%s %s %s %d %.2fs",
        request.state.request_id,
        request.method,
        getattr(request.scope.get("route"), "path", "-"),
        response.status_code,
        time.monotonic() - start,
    )
    return response


@app.get("/health")
async def health() -> dict:
    async with db() as s:
        return await s.one(
            "SELECT current_database() AS database,version_num AS migration FROM alembic_version"
        )


for module in [auth, documents, chat, summaries, billing, admin]:
    app.include_router(module.router, prefix="/api/v1")
