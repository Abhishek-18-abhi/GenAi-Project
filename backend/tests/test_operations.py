"""Local-only concurrency, privacy and failure-mode checks. No network sockets."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from app import main
from app.api.v1 import documents, security
from app.core import database, operations
from app.workers import ingestion
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError


def test_bounded_local_status_load(monkeypatch, caplog):
    monkeypatch.setattr(main, "runtime_ready", AsyncMock(return_value=True))
    monkeypatch.setattr(main, "by_ip", AsyncMock())

    @asynccontextmanager
    async def probe():
        session = AsyncMock()
        session.one.return_value = {"ok": 1}
        yield session

    monkeypatch.setattr(security, "db", probe)

    async def load():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"
        ) as client:
            async def worker():
                durations = []
                for _ in range(8):
                    start = time.perf_counter()
                    result = await client.get("/api/v1/status?token=private-marker")
                    durations.append((time.perf_counter() - start) * 1000)
                    assert result.status_code == 200
                    assert set(result.json()) == {"status", "components", "timestamp", "version"}
                    assert result.headers["cache-control"] == "private, no-store"
                return durations

            return sorted(sum(await asyncio.gather(*(worker() for _ in range(8))), []))

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        times = asyncio.run(load())
    assert len(times) == 64
    messages = [r.getMessage() for r in caplog.records if r.name == "uvicorn.error"]
    assert len(messages) == 64
    assert "private-marker" not in "".join(messages)
    assert len({json.loads(m)["request_id"] for m in messages}) == 64
    assert operations.snapshot()["sample_size"] <= 256
    print(f"ASGI status check, fake database, 64 requests / 8 workers: p50 {times[31]:.1f} ms p95 {times[60]:.1f} ms")


def test_failed_checkout_retries_are_bounded(monkeypatch):
    session = AsyncMock()
    session.__aenter__.return_value = session
    session.connection.side_effect = OperationalError("private query", {}, RuntimeError())
    monkeypatch.setattr(database, "Repository", lambda engine: session)
    monkeypatch.setattr(database.asyncio, "sleep", AsyncMock())

    async def checkout():
        async with database.db():
            pytest.fail("must not yield an unverified connection")

    with pytest.raises(OperationalError):
        asyncio.run(checkout())
    assert session.connection.await_count == 3
    session.commit.assert_not_awaited()


def test_pressure_alerts_do_not_change_plan_limits(monkeypatch, caplog):
    monkeypatch.setattr(operations.settings, "global_monthly_tokens", 100)
    monkeypatch.setattr(operations.settings, "global_monthly_cents", 100)
    assert not operations.budget_warning(79, 799999)
    assert operations.budget_warning(80, 0)
    assert operations.budget_warning(0, 800000)
    uid = uuid4()
    s = AsyncMock()
    s.one.return_value = {"bytes": 0, "busy": 0}
    plan = {"upload_slots": 1, "stored_mb": 1}
    asyncio.run(documents.capacity(s, uid, plan, 1024**2))
    with pytest.raises(HTTPException) as caught:
        asyncio.run(documents.capacity(s, uid, plan, 1024**2 + 1))
    assert caught.value.status_code == 402
    assert "account_storage_pressure" in caplog.text and str(uid) not in caplog.text


def test_recovery_dispatch_bounded_and_tolerates_queue_outage(monkeypatch, caplog):
    uid = uuid4()
    docs = [uuid4() for _ in range(4)]
    session = AsyncMock()
    session.rows.return_value = [{"document_id": did} for did in docs]

    @asynccontextmanager
    async def local_db(actor):
        assert actor == uid
        yield session

    gate = asyncio.Event()
    started = set()

    async def publish(actor, did):
        assert actor == uid
        started.add(did)
        if len(started) == 4:
            gate.set()
        await asyncio.wait_for(gate.wait(), timeout=1)
        if did == docs[0]:
            raise RuntimeError("private-marker")

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setattr(ingestion, "db", local_db)
    monkeypatch.setattr(ingestion, "wake", publish)
    asyncio.run(ingestion.dispatch(uid))
    assert set(docs) == started
    assert "LIMIT 4 FOR UPDATE SKIP LOCKED" in session.rows.await_args.args[0]
    assert "private-marker" not in caplog.text
    assert caplog.text.count("queue_publish_failed") == 1


def test_status_reuses_successful_limit_window_check(monkeypatch):
    from app.services import limits
    from starlette.requests import Request

    request = Request({"type": "http", "path": "/api/v1/status", "method": "GET", "headers": []})
    monkeypatch.setattr(limits, "limit", AsyncMock())
    monkeypatch.setattr(security, "db", lambda: pytest.fail("redundant database checkout"))
    asyncio.run(limits.by_ip(request))
    assert asyncio.run(security.public_status(request))["status"] == "ok"
