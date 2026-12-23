import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.api.v1 import documents
from app.workers.ingestion import PDF_FAILURE_REASONS


def test_library_scopes_query_and_returns_safe_failure_reasons(monkeypatch):
    uid = uuid4()
    known_reason = PDF_FAILURE_REASONS["No text"]
    rows = [
        {"status": "failed", "error": known_reason, "managed": True},
        {"status": "failed", "error": "Internal exception details", "managed": True},
        {"status": "failed", "error": None, "managed": False},
        {"status": "processing", "error": None, "managed": True},
    ]
    query = AsyncMock(return_value=rows)
    dispatch = AsyncMock()

    @asynccontextmanager
    async def db(owner):
        assert owner == uid
        yield SimpleNamespace(rows=query)

    monkeypatch.setattr(documents, "db", db)
    monkeypatch.setattr(documents, "dispatch", dispatch)
    files = asyncio.run(documents.library({"id": uid}, q="100%"))

    sql = query.call_args.args[0]
    assert "WHERE d.user_id=:uid" in sql and "j.user_id=d.user_id" in sql
    assert "strpos(lower(d.filename),lower(:q))" in sql
    assert "j.attempts,j.id IS NOT NULL AS managed" in sql
    assert "content" not in sql and "SELECT *" not in sql
    assert query.call_args.kwargs == {"uid": uid, "q": "100%"}
    assert [d["error"] for d in files] == [
        known_reason,
        "Indexing failed. Retry this PDF.",
        "Indexing failed. Upload the original PDF again.",
        None,
    ]
    dispatch.assert_awaited_once_with(uid)
