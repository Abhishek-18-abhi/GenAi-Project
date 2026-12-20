"""Idempotent background job. Only the claiming worker writes results."""

import asyncio
import logging
from uuid import UUID

from ..core.database import db
from ..services.chunker import chunks
from ..services.embeddings import embed
from ..services.pdf_parser import parse
from ..services.storage import storage
from ..services.usage_service import meter
from ..services.vector_store import save


def process(did: UUID, data: bytes | None = None) -> tuple:
    pages = parse(data if data is not None else storage.read(did))
    parts = chunks(pages)
    return pages, parts, embed([v for _, v in parts])


async def ingest(uid: UUID, did: UUID, rid: UUID, data: bytes | None = None) -> None:
    params = {"uid": uid, "did": did}
    async with db() as s:
        row = await s.one(
            """UPDATE documents SET status='processing' WHERE id=:did AND user_id=:uid
            AND status='pending' RETURNING page_count""",
            **params,
        )
    if not row:
        return
    try:
        pages, parts, vectors = await asyncio.to_thread(process, did, data)
        async with db() as s:
            if await s.one(
                "UPDATE documents SET status='ready' WHERE id=:did AND user_id=:uid RETURNING id",
                **params,
            ):
                await save(s, uid, did, pages, parts, vectors)
    except Exception as exc:  # noqa: BLE001 - refund reservations for any job failure
        logging.getLogger(__name__).error(
            "Ingestion %s failed (%s)", did, type(exc).__name__
        )
        async with db() as s:
            if await s.one(
                """UPDATE documents SET status='failed',error=:err
            WHERE id=:did AND user_id=:uid RETURNING id""",
                err="Could not index PDF. Check the text layer and embedding service.",
                **params,
            ):
                await meter(s, uid, rid, -1, -row["page_count"])
