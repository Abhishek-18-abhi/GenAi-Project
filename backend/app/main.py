"""DocuMind REST API."""

import asyncio
import hmac
import logging
import os
import time
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

from .api.v1 import (
    access,
    admin,
    admin_phase2,
    admin_phase4,
    admin_plans_v2,
    admin_rbac,
    auth,
    billing,
    chat,
    collaboration,
    documents,
    intelligence,
    productivity,
    security,
    study,
    summaries,
    tools,
)
from .core.config import settings
from .core.database import actor
from .core.health import check_runtime_role, production, role_ready, runtime_ready
from .llm.factory import gateway_token
from .services.limits import by_ip


@asynccontextmanager
async def lifespan(app):
    worker = None
    role_check = None
    if production():
        if not role_ready(await check_runtime_role()):
            raise RuntimeError("Database runtime role is not ready.")
    elif not os.getenv("TEST_NEON"):
        role_check = asyncio.create_task(check_runtime_role())
    if not os.getenv("VERCEL") and not os.getenv("TEST_NEON"):
        from .workers.ingestion import poll

        worker = asyncio.create_task(poll())
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        if role_check:
            role_check.cancel()
            await asyncio.gather(role_check, return_exceptions=True)


app = FastAPI(title="DocuMind AI", version="1.0", lifespan=lifespan)
logger = logging.getLogger("uvicorn.error")
app.state.limiter = Limiter(key_func=get_remote_address, default_limits=["90/minute"])
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins.split(","),
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Documind-Client",
        "X-Session-ID",
        "X-Upload-Ticket",
    ],
)


def failure(request: Request, status: int, message: str | dict) -> JSONResponse:
    return JSONResponse(
        {"detail": message, "request_id": request.state.request_id}, status_code=status
    )


@app.exception_handler(HTTPException)
async def problem(request: Request, error: HTTPException) -> JSONResponse:
    detail = error.detail if isinstance(error.detail, dict) else str(error.detail)
    return failure(request, error.status_code, detail)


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
    gateway_token.set(
        request.headers.get("x-vercel-oidc-token", "") if os.getenv("VERCEL") else ""
    )
    actor.set(None)
    start = time.perf_counter()
    request.state.started = start
    try:
        if not await runtime_ready():
            return JSONResponse(
                {"status": "unavailable"},
                status_code=503,
                headers={"Cache-Control": "private, no-store"},
            )
        await by_ip(request)
        response = await call_next(request)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else str(exc.detail)
        response = failure(request, exc.status_code, detail)
    except (OperationalError, InterfaceError, PoolTimeout) as exc:
        # Log only the route template and driver metadata, never SQL or parameters.
        driver = getattr(exc, "orig", None)
        logger.error(
            "%s database %s route=%s driver=%s state=%s disconnected=%s",
            request.state.request_id,
            type(exc).__name__,
            getattr(request.scope.get("route"), "path", "-"),
            type(driver).__name__,
            getattr(driver, "sqlstate", None),
            getattr(exc, "connection_invalidated", False),
        )
        response = failure(
            request, 503, "Database temporarily unavailable. Please retry."
        )
        response.headers["Retry-After"] = "1"
    except Exception as exc:  # noqa: BLE001 - never send internal errors to clients
        logger.error("%s exception %s", request.state.request_id, type(exc).__name__)
        response = failure(request, 500, "Request failed. Please retry.")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Request-ID"] = request.state.request_id
    logger.info(
        "%s %s %s %d %.2fs",
        request.state.request_id,
        request.method,
        getattr(request.scope.get("route"), "path", "-"),
        response.status_code,
        time.perf_counter() - start,
    )
    return response


class Delivery(BaseModel):
    uid: UUID
    did: UUID
    sig: str = Field(pattern="^[0-9a-f]{64}$")
    timestamp: int
    proof: str = Field(pattern="^[0-9a-f]{64}$")


@app.post("/api/v1/internal/index", include_in_schema=False)
async def delivery(job: Delivery):
    from .workers.ingestion import consume, signature

    expected = hmac.digest(
        settings.jwt_secret.get_secret_value().encode(),
        f"delivery:{job.timestamp}:{job.sig}".encode(),
        "sha256",
    ).hex()
    if (
        abs(time.time() - job.timestamp) > 60
        or not hmac.compare_digest(expected, job.proof)
        or not hmac.compare_digest(signature(job.uid, job.did), job.sig)
    ):
        raise HTTPException(403, "Invalid job.")
    await consume(job.model_dump(mode="json"))
    return {"ok": True}


@app.get("/api/v1/internal/recover", include_in_schema=False)
async def recover(request: Request):
    from .workers.ingestion import recover_due

    secret = os.getenv("CRON_SECRET", "")
    auth = request.headers.get("authorization", "")
    if len(secret) < 32 or not hmac.compare_digest(
        auth.encode(), ("Bearer " + secret).encode()
    ):
        raise HTTPException(403, "Invalid scheduler credentials.")
    return await recover_due()


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


for module in [
    access,
    auth,
    documents,
    chat,
    summaries,
    tools,
    billing,
    admin,
    admin_phase2,
    admin_phase4,
    admin_plans_v2,
    admin_rbac,
    productivity,
    study,
    intelligence,
    collaboration,
    security,
]:
    app.include_router(module.router, prefix="/api/v1")
