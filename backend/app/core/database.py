"""Short async transactions over the Neon pool."""

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any
from uuid import UUID

from sqlalchemy import make_url, text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from .config import settings

actor = ContextVar("actor", default=None)
url = make_url(settings.database_url.get_secret_value())
if url.database != "documind":
    raise ValueError("Expected documind")
engine = create_async_engine(
    url.set(drivername="postgresql+psycopg"),
    pool_pre_ping=True,
    # Bound connection growth and backpressure on each warm serverless instance.
    pool_size=5,
    max_overflow=3,
    pool_timeout=3,
    hide_parameters=True,
    connect_args={"prepare_threshold": None, "connect_timeout": 10},
)


class Repository(AsyncSession):
    """Bind all values and return ordinary dictionaries."""

    async def rows(self, sql: str, **params: Any) -> list[dict]:
        result = await self.execute(text(sql), params)
        return [dict(row) for row in result.mappings()] if result.returns_rows else []

    async def one(self, sql: str, **params: Any) -> dict:
        return next(iter(await self.rows(sql, **params)), {})


@asynccontextmanager
async def db(uid: UUID | None = None) -> AsyncIterator[Repository]:
    """Retry initial checkout only, never replay writes."""
    async with Repository(engine) as session:
        started = asyncio.get_running_loop().time()
        tenant = uid or actor.get()
        for retry in range(3):
            try:
                await session.connection()
                if tenant:
                    await session.execute(
                        text("select set_config('documind.uid',:uid,true)"),
                        {"uid": str(tenant)},
                    )
                break
            except (OperationalError, InterfaceError):
                await session.rollback()
                # A slow checkout already consumed the retry window. Do not
                # multiply a database outage by four connection timeouts.
                if retry == 2 or asyncio.get_running_loop().time() - started >= 3:
                    raise
                await asyncio.sleep(0.25 * 2**retry)
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
