"""Short async transactions over the Neon pool."""

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import make_url, text
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from .config import settings

url = make_url(settings.database_url.get_secret_value())
if url.database != "documind":
    raise ValueError("Expected documind")
engine = create_async_engine(
    url.set(drivername="postgresql+psycopg"),
    pool_pre_ping=True,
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
async def db() -> AsyncIterator[Repository]:
    """Retry initial checkout only, never replay writes."""
    async with Repository(engine) as session:
        for retry in range(4):
            try:
                await session.connection()
                break
            except (OperationalError, InterfaceError):
                await session.rollback()
                if retry == 3:
                    raise
                await asyncio.sleep(2**retry)
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
