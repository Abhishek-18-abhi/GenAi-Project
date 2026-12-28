"""Database leases fence stale deliveries. Each committed batch is restartable."""

import asyncio
import hashlib
import hmac
import logging
import os
import time
from uuid import UUID, uuid4

from ..core.config import settings
from ..core.database import db
from ..core.operations import alert
from ..services.chunker import chunks
from ..services.embeddings import embed
from ..services.pdf_parser import parse_range
from ..services.usage_service import meter
from ..services.vector_store import save

log = logging.getLogger(__name__)
DUE = """((state='pending' AND available_at<=now()) OR (state='processing' AND expires_at<=now()))"""
TOPIC = "documind-ingest"
INDEXING_CANCELLED = "Indexing cancelled."
INDEXING_TIMEOUT = "Processing timed out repeatedly. Retry or upload a smaller file."
INDEXING_UNAVAILABLE = "Indexing service unavailable. Retry this PDF in a moment."
PDF_FAILURE_REASONS = {
    "No text": "No readable text detected. Try a clearer scan or a searchable PDF.",
    "Checksum mismatch": "Incomplete PDF. Upload the original file again.",
    "Too much text": "This PDF exceeds the indexing limit. Split it into smaller files.",
    "PDF unreadable or exceeds safe processing limits.": (
        "Page extraction failed. Retry or export a smaller searchable PDF."
    ),
}
PUBLIC_FAILURE_REASONS = frozenset(
    (INDEXING_CANCELLED, INDEXING_TIMEOUT, INDEXING_UNAVAILABLE, *PDF_FAILURE_REASONS.values())
)


def signature(uid, did):
    return hmac.digest(
        settings.jwt_secret.get_secret_value().encode(),
        f"ingest:{uid}:{did}".encode(),
        "sha256",
    ).hex()


async def wake(uid, did, delay=0):
    if not os.getenv("VERCEL"):
        return
    from vercel.queue import send

    await asyncio.wait_for(
        send(
            TOPIC,
            {"uid": str(uid), "did": str(did), "sig": signature(uid, did)},
            delay=delay,
        ),
        8,
    )


async def dispatch(uid):
    """Recover missed publishes when a user visits the library."""
    if not os.getenv("VERCEL"):
        return
    async with db(uid) as s:
        rows = await s.rows(
            f"""WITH due AS (
                SELECT document_id FROM ingestion_jobs WHERE user_id=:uid AND {DUE}
                AND (notified_at IS NULL OR notified_at<now()-interval '60 seconds')
                ORDER BY available_at LIMIT 4 FOR UPDATE SKIP LOCKED
            ) UPDATE ingestion_jobs SET notified_at=now() WHERE user_id=:uid
            AND document_id IN (SELECT document_id FROM due) RETURNING document_id""",
            uid=uid,
        )

    async def publish(job):
        try:
            await wake(uid, job["document_id"])
        except Exception as err:
            alert("queue_publish_failed")
            log.warning("Queue notification failed (%s)", type(err).__name__)

    await asyncio.gather(*(publish(job) for job in rows))


async def claim_due() -> list[dict]:
    """Claim only due identifiers. Each job runs in its own tenant context."""
    async with db() as s:
        return await s.rows("SELECT * FROM public.dm_claim_notifications()")


async def recover_due():
    """Republish a bounded set even if no user has returned to the library."""
    if not os.getenv("VERCEL"):
        return {"published": 0, "failed": 0}
    rows = await claim_due()
    gate = asyncio.Semaphore(4)

    async def publish(row):
        async with gate:
            try:
                await wake(row["user_id"], row["document_id"])
                return 1
            except Exception as exc:
                alert("queue_publish_failed")
                log.warning("Scheduled notification failed (%s)", type(exc).__name__)
                return 0

    count = sum(await asyncio.gather(*(publish(row) for row in rows)))
    return {"published": count, "failed": len(rows) - count}


async def fail(s, job, message):
    uid, did = job["user_id"], job["document_id"]
    keys = dict(uid=uid, did=did)
    changed = await s.one(
        """UPDATE ingestion_jobs SET state='failed',lease=NULL,expires_at=NULL,updated_at=now()
    WHERE user_id=:uid AND document_id=:did AND state IN ('pending','processing') RETURNING usage_id""",
        **keys,
    )
    if changed:
        if message != INDEXING_CANCELLED:
            alert("index_failed")
        doc = await s.one(
            """UPDATE documents SET status='failed',error=:msg WHERE user_id=:uid AND id=:did RETURNING page_count""",
            msg=message,
            **keys,
        )
        await meter(s, uid, changed["usage_id"], -1, -doc["page_count"])


def process(data, job):
    if hashlib.sha256(data).hexdigest() != job["checksum"]:
        raise ValueError("Checksum mismatch")
    start = job["next_page"]
    pages = parse_range(data, start)
    chars = job["chars"] + sum(map(len, pages))
    if not pages or chars > 4_000_000:
        raise ValueError("Too much text")
    done = start + len(pages) > job["page_count"]
    if done and not chars:
        raise ValueError("No text")
    parts = [(i + start - 1, text) for i, text in chunks(pages)]
    try:
        vectors = embed([v for _, v in parts]) if parts else []
    except (ValueError, AttributeError) as exc:
        # Model load errors can recover on a new delivery. They do not imply a bad PDF.
        raise RuntimeError("Embedding unavailable") from exc
    return pages, parts, vectors, chars, done


async def step(uid: UUID, did: UUID, cached: dict | None = None) -> int | None:
    keys = dict(uid=uid, did=did)
    lease = uuid4()
    async with db(uid) as s:
        job = await s.one(
            f"""SELECT j.*,d.checksum,d.page_count FROM ingestion_jobs j JOIN documents d
        ON d.id=j.document_id AND d.user_id=j.user_id WHERE j.user_id=:uid AND j.document_id=:did
        AND {DUE} FOR UPDATE OF j SKIP LOCKED""",
            **keys,
        )
        if not job:
            return None
        if job["attempts"] >= 3:
            await fail(s, job, INDEXING_TIMEOUT)
            return None
        await s.rows(
            """UPDATE ingestion_jobs SET state='processing',attempts=attempts+1,lease=:lease,
        expires_at=now()+interval '270 seconds',updated_at=now() WHERE document_id=:did AND user_id=:uid""",
            **keys,
            lease=lease,
        )
        await s.rows(
            "UPDATE documents SET status='processing' WHERE id=:did AND user_id=:uid",
            **keys,
        )
    try:
        # A delivery-local cache never crosses an owner or checksum boundary.
        key = (uid, did, job["checksum"])
        if cached is None or key not in cached:
            async with db(uid) as s:
                blob = await s.one(
                    "SELECT content FROM document_blobs WHERE document_id=:did AND user_id=:uid",
                    **keys,
                )
            data = blob["content"]
            if cached is not None:
                cached[key] = data
        else:
            data = cached[key]
        pages, parts, vectors, chars, done = await asyncio.wait_for(
            asyncio.to_thread(process, data, job), 210
        )
        async with db(uid) as s:
            if not await s.one(
                """UPDATE ingestion_jobs SET state=:state,next_page=next_page+:pages,
            next_position=next_position+:parts,chars=:chars,attempts=0,lease=NULL,expires_at=NULL,
            available_at=now(),updated_at=now(),notified_at=now()
            WHERE user_id=:uid AND document_id=:did AND lease=:lease AND expires_at>now() RETURNING id""",
                **keys,
                lease=lease,
                state="ready" if done else "pending",
                pages=len(pages),
                parts=len(parts),
                chars=chars,
            ):
                return None
            await save(
                s,
                uid,
                did,
                pages,
                parts,
                vectors,
                job["next_page"],
                job["next_position"],
            )
            if done:
                await s.rows(
                    "UPDATE documents SET status='ready',error=NULL WHERE id=:did AND user_id=:uid",
                    **keys,
                )
        return None if done else 0
    except Exception as err:
        log.warning(
            "Index batch failed (%s, cause=%s, page=%s)",
            type(err).__name__,
            type(err.__cause__).__name__,
            job["next_page"],
        )
        async with db(uid) as s:
            row = await s.one(
                "SELECT * FROM ingestion_jobs WHERE user_id=:uid AND document_id=:did AND lease=:lease FOR UPDATE",
                **keys,
                lease=lease,
            )
            if not row:
                return None
            if row["attempts"] >= 3 or isinstance(err, ValueError):
                await fail(
                    s,
                    row,
                    PDF_FAILURE_REASONS.get(str(err), INDEXING_UNAVAILABLE),
                )
                return None
            delay = 5 * 2 ** row["attempts"]
            await s.rows(
                """UPDATE ingestion_jobs SET state='pending',lease=NULL,expires_at=NULL,
            available_at=now()+make_interval(secs=>:seconds),notified_at=NULL,updated_at=now()
            WHERE document_id=:did AND user_id=:uid""",
                **keys,
                seconds=delay,
            )
            alert("index_retry")
            return delay


async def consume(payload: dict[str, str]):
    uid, did = UUID(payload["uid"]), UUID(payload["did"])
    if not hmac.compare_digest(signature(uid, did), payload["sig"]):
        return
    # Each step independently leases and commits. Allow 210s for a slow
    # final batch plus time to publish before the callback deadline.
    started = time.monotonic()
    cache = {}
    for _ in range(4):
        delay = await step(uid, did, cache)
        if delay != 0 or time.monotonic() - started >= 20:
            break
    cache.clear()
    if delay is not None:
        await wake(uid, did, delay)
    else:
        # Redelivery after a hard stop may arrive before the abandoned lease expires.
        async with db(uid) as s:
            row = await s.one(
                """SELECT greatest(1,ceil(extract(epoch FROM
            (coalesce(expires_at,available_at)-now()))))::int AS wait FROM ingestion_jobs
            WHERE document_id=:did AND user_id=:uid AND state IN ('pending','processing')""",
                uid=uid,
                did=did,
            )
        if row:
            await wake(uid, did, row["wait"])


async def poll():
    """Process local batches with the same restricted role as the HTTP app."""
    while True:
        try:
            jobs = await claim_due()
            for job in jobs:
                # A successful partial batch sets notified_at. Continue it here
                # without waiting for the next notification recovery window.
                while await step(job["user_id"], job["document_id"]) == 0:
                    await asyncio.sleep(0)
            if jobs:
                continue
        except Exception as err:
            log.error("Queue error (%s)", type(err).__name__)
        await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(poll())
