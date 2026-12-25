"""Offline unit tests for Phase 6 productivity backend, contracts, and migration 018."""

import ast
import asyncio
import base64
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.api.v1 import auth, chat, documents, productivity
from app.main import app
from app.schemas.requests import (
    MAX_TAG_LEN,
    MAX_TAGS,
    ChatUpdate,
    DocumentUpdate,
    pdf_filename,
    sanitize_tags,
)
from fastapi import HTTPException
from pydantic import ValidationError

MIGRATION_018 = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "018_phase6_productivity.py"
)


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("PhD-Thesis-2026.pdf", "academic"),
        ("arxiv_paper_transformers.pdf", "academic"),
        ("Q4_Invoice_Acme.pdf", "finance"),
        ("annual_tax_statement.pdf", "finance"),
        ("Mutual_NDA_Agreement.pdf", "legal"),
        ("software_license_terms.pdf", "legal"),
        ("API_Reference_v3.pdf", "technical"),
        ("system_architecture_spec.pdf", "technical"),
        ("Quarterly_Report_Q1.pdf", "report"),
        ("executive_summary_deck.pdf", "report"),
        ("Software_Engineer_Resume.pdf", "personal"),
        ("travel_itinerary.pdf", "personal"),
        ("untitled_scan_001.pdf", "general"),
        ("notes_misc_42.pdf", "academic"),
        ("xyz123.pdf", "general"),
    ],
)
def test_classify_document(filename: str, expected: str) -> None:
    assert productivity.classify_document(filename) == expected


def test_validate_avatar_accepts_png_jpeg_webp() -> None:
    samples = [
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, "image/png"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 16, "image/jpeg"),
        (b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 16, "image/webp"),
    ]
    for raw, mime in samples:
        uri = productivity.validate_avatar(raw)
        assert uri == f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    # Exact 100 KB limit is accepted.
    max_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * (
        productivity.MAX_AVATAR_BYTES - 8
    )
    assert productivity.validate_avatar(max_png).startswith("data:image/png;base64,")


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
        b"<!DOCTYPE html><html><body>hi</body></html>",
        b"GIF89a\x01\x00\x01\x00",
        b"RIFF\x00\x00\x00\x00AVI ",
        b"not an image at all",
        b"\x89PNG\r\n\x1a\n" + b"\x00" * productivity.MAX_AVATAR_BYTES,
    ],
)
def test_validate_avatar_rejects_invalid_or_oversized(bad: bytes) -> None:
    with pytest.raises(ValueError):
        productivity.validate_avatar(bad)


def test_pdf_filename_and_tag_sanitization() -> None:
    assert pdf_filename("  Orchid.pdf  ") == "Orchid.pdf"
    for bad in ("wrong", ".pdf", "../a.pdf", "a/b.pdf", "a\\b.pdf", "x" * 181 + ".pdf"):
        with pytest.raises(ValueError):
            pdf_filename(bad)

    assert sanitize_tags(["  Alpha  ", "alpha", "", "Beta"]) == ["Alpha", "Beta"]
    assert len(sanitize_tags([f"tag{i}" for i in range(MAX_TAGS)])) == MAX_TAGS
    with pytest.raises(ValueError):
        sanitize_tags([f"tag{i}" for i in range(MAX_TAGS + 1)])
    with pytest.raises(ValueError):
        sanitize_tags(["a" * (MAX_TAG_LEN + 1)])
    with pytest.raises(ValueError):
        sanitize_tags(["bad\ntag"])

    update = DocumentUpdate(filename="  Report.pdf ", tags=[" Finance ", "finance"])
    assert update.filename == "Report.pdf"
    assert update.tags == ["Finance"]
    with pytest.raises(ValidationError):
        DocumentUpdate(last_page=0)


def test_bulk_action_validation() -> None:
    ids = [uuid4() for _ in range(3)]
    parsed = documents.BulkAction(ids=ids, action="move", folder_id=uuid4())
    assert parsed.action == "move" and len(parsed.ids) == 3

    with pytest.raises(ValidationError):
        documents.BulkAction(ids=[], action="trash")
    with pytest.raises(ValidationError):
        documents.BulkAction(ids=[uuid4() for _ in range(51)], action="trash")
    with pytest.raises(ValidationError):
        documents.BulkAction(ids=[uuid4()], action="archive")  # type: ignore[arg-type]


def test_update_models_track_explicit_nulls() -> None:
    m_clear = productivity.MessageUpdate(feedback=None)
    assert "feedback" in m_clear.model_fields_set and m_clear.feedback is None
    m_save = productivity.MessageUpdate(is_saved=True)
    assert m_save.model_fields_set == {"is_saved"}

    f_root = productivity.FolderUpdate(parent_id=None)
    assert "parent_id" in f_root.model_fields_set and f_root.parent_id is None

    c_title = ChatUpdate(title="  Revised  ")
    assert c_title.title == "Revised" and c_title.model_fields_set == {"title"}
    with pytest.raises(ValidationError):
        ChatUpdate(title="   ")
    with pytest.raises(ValidationError):
        ChatUpdate(title="x" * 71)


def test_preferences_size_limit() -> None:
    assert productivity._validate_preferences({"theme": "dark"}) == '{"theme": "dark"}'
    with pytest.raises(HTTPException) as exc:
        productivity._validate_preferences({"blob": "x" * 5000})
    assert exc.value.status_code == 422


def test_migration_018_structure_and_rls() -> None:
    source = MIGRATION_018.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MIGRATION_018))
    func_names = {
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    assert {"upgrade", "downgrade"} <= func_names
    assert 'revision = "018"' in source
    assert 'down_revision = "017"' in source

    for table in ("folders", "annotations", "notifications"):
        assert f"CREATE TABLE public.{table}" in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "public.dm_uid()" in source
    assert "NO FORCE ROW LEVEL SECURITY" in source
    assert "DISABLE ROW LEVEL SECURITY" in source
    assert "documind_app" in source and "documind_web" in source
    assert "password_hash" not in source


def test_phase6_routes_registered() -> None:
    schema = app.openapi()
    routes = {
        (method.upper(), path)
        for path, ops in schema["paths"].items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    expected = {
        ("GET", "/api/v1/dashboard"),
        ("GET", "/api/v1/search"),
        ("GET", "/api/v1/folders"),
        ("POST", "/api/v1/folders"),
        ("PATCH", "/api/v1/folders/{fid}"),
        ("DELETE", "/api/v1/folders/{fid}"),
        ("GET", "/api/v1/annotations"),
        ("POST", "/api/v1/annotations"),
        ("DELETE", "/api/v1/annotations/{aid}"),
        ("GET", "/api/v1/notifications"),
        ("PATCH", "/api/v1/notifications/{nid}/read"),
        ("POST", "/api/v1/notifications/read-all"),
        ("PATCH", "/api/v1/profile"),
        ("POST", "/api/v1/profile/avatar"),
        ("DELETE", "/api/v1/profile/avatar"),
        ("GET", "/api/v1/messages/saved"),
        ("PATCH", "/api/v1/messages/{mid}"),
        ("POST", "/api/v1/documents/bulk"),
        ("POST", "/api/v1/documents/{did}/open"),
        ("POST", "/api/v1/documents/{did}/trash"),
        ("POST", "/api/v1/documents/{did}/restore"),
        ("GET", "/api/v1/documents/{did}/search"),
    }
    missing = expected - routes
    assert not missing, f"Missing routes: {sorted(missing)}"

    # Ensure static /documents/bulk precedes any /documents/{did} route conflict.
    post_doc_paths = [
        route.path
        for route in documents.router.routes
        if hasattr(route, "methods") and "POST" in route.methods
    ]
    assert "/documents/bulk" in post_doc_paths
    assert post_doc_paths.index("/documents/bulk") < post_doc_paths.index(
        "/documents/{did}/open"
    )


def test_auth_me_includes_phase6_defaults(monkeypatch) -> None:
    uid = uuid4()
    one = AsyncMock(return_value={})

    @asynccontextmanager
    async def fake_db(_uid):
        yield SimpleNamespace(one=one)

    monkeypatch.setattr(auth, "db", fake_db)
    result = asyncio.run(
        auth.profile(
            {
                "id": uid,
                "email": "qa@example.org",
                "role": "user",
                "name": "QA",
                "sid": uuid4(),
            }
        )
    )
    assert "sid" not in result
    assert result["preferences"] == {}
    assert result["avatar_data"] is None

    one_populated = AsyncMock(
        return_value={"preferences": {"theme": "dark"}, "avatar_data": "data:image/png;base64,AA=="}
    )

    @asynccontextmanager
    async def fake_db_populated(_uid):
        yield SimpleNamespace(one=one_populated)

    monkeypatch.setattr(auth, "db", fake_db_populated)
    populated = asyncio.run(
        auth.profile(
            {
                "id": uid,
                "email": "qa@example.org",
                "role": "user",
                "name": "QA",
                "sid": uuid4(),
            }
        )
    )
    assert populated["preferences"] == {"theme": "dark"}
    assert populated["avatar_data"] == "data:image/png;base64,AA=="


def test_chat_patch_preserves_exact_title_contract(monkeypatch) -> None:
    uid, cid = uuid4(), uuid4()
    one = AsyncMock(return_value={"title": "Revised"})

    @asynccontextmanager
    async def fake_db(_uid):
        yield SimpleNamespace(one=one)

    monkeypatch.setattr(chat, "db", fake_db)
    res = asyncio.run(
        chat.rename_chat(cid, ChatUpdate(title="  Revised  "), {"id": uid})
    )
    assert res == {"title": "Revised"}
    assert "RETURNING title" in one.call_args.args[0]


def test_library_filters_and_trash(monkeypatch) -> None:
    uid, fid = uuid4(), uuid4()
    query = AsyncMock(return_value=[])
    dispatch = AsyncMock()

    @asynccontextmanager
    async def fake_db(_uid):
        yield SimpleNamespace(rows=query)

    monkeypatch.setattr(documents, "db", fake_db)
    monkeypatch.setattr(documents, "dispatch", dispatch)

    asyncio.run(
        documents.library(
            {"id": uid},
            q="inv",
            folder_id=fid,
            tag="q4",
            category="Finance",
            favorites=True,
            recent=True,
            trashed=True,
            sort="name",
        )
    )
    sql = query.call_args.args[0]
    assert "d.deleted_at IS NOT NULL" in sql
    assert "d.folder_id=:folder_id" in sql
    assert ":tag = ANY(d.tags)" in sql
    assert "lower(d.category)=lower(:category)" in sql
    assert "d.is_favorite=true" in sql
    assert "d.last_opened_at IS NOT NULL" in sql
    assert "ORDER BY lower(d.filename) ASC, d.created_at DESC" in sql
    assert query.call_args.kwargs == {
        "uid": uid,
        "q": "inv",
        "folder_id": fid,
        "tag": "q4",
        "category": "Finance",
    }
