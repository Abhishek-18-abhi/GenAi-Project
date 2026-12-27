"""Phase 4 backend tests: workflows, SLA badges, internal-note isolation, canned responses, announcements v2, and migration 033."""

from __future__ import annotations

import ast
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import admin_phase4
from app.core.security import user as get_current_user
from app.main import app

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "033_admin_phase4_workflows.py"
)


class _FakeSession:
    def __init__(self, one_results=None, rows_results=None):
        self.one_results = list(one_results or [])
        self.rows_results = list(rows_results or [])
        self.queries: list[tuple[str, dict]] = []

    async def one(self, sql: str, **params):
        self.queries.append((sql, params))
        if self.one_results:
            return self.one_results.pop(0)
        return None

    async def rows(self, sql: str, **params):
        self.queries.append((sql, params))
        if self.rows_results:
            return self.rows_results.pop(0)
        return []


def _fake_db_factory(session: _FakeSession):
    @asynccontextmanager
    async def _ctx(_uid=None):
        yield session

    return _ctx


def _make_user(role: str = "admin", admin_role: str | None = "admin", **extra):
    return {
        "id": extra.pop("id", uuid4()),
        "sid": extra.pop("sid", uuid4()),
        "email": extra.pop("email", "admin@example.com"),
        "name": extra.pop("name", "Admin User"),
        "role": role,
        "admin_role": admin_role,
        **extra,
    }


def _client_as(u: dict | None):
    if u is None:
        app.dependency_overrides.pop(get_current_user, None)
    else:
        app.dependency_overrides[get_current_user] = lambda: u
    return TestClient(app)


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    async def _ready():
        return True

    async def _noop_ip(_request):
        return None

    monkeypatch.setattr(app_main, "runtime_ready", _ready)
    monkeypatch.setattr(app_main, "by_ip", _noop_ip)
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Pure helpers: transitions, SLA, internal-note stripping, audience, schedule
# ---------------------------------------------------------------------------


def test_inquiry_transitions_valid_and_invalid():
    admin_phase4.validate_inquiry_transition("new", "in_review")
    admin_phase4.validate_inquiry_transition("in_review", "need_info")
    admin_phase4.validate_inquiry_transition("need_info", "approved")
    admin_phase4.validate_inquiry_transition("approved", "converted")
    admin_phase4.validate_inquiry_transition("rejected", "in_review")
    admin_phase4.validate_inquiry_transition("new", "new")

    with pytest.raises(ValueError):
        admin_phase4.validate_inquiry_transition("converted", "new")
    with pytest.raises(ValueError):
        admin_phase4.validate_inquiry_transition("rejected", "approved")
    with pytest.raises(ValueError):
        admin_phase4.validate_inquiry_transition("new", "unknown_state")


def test_ticket_transitions_valid_and_invalid():
    admin_phase4.validate_ticket_transition("open", "in_progress")
    admin_phase4.validate_ticket_transition("in_progress", "awaiting_user")
    admin_phase4.validate_ticket_transition("awaiting_user", "resolved")
    admin_phase4.validate_ticket_transition("resolved", "open")  # reopen
    admin_phase4.validate_ticket_transition("closed", "open")  # reopen
    admin_phase4.validate_ticket_transition("resolved", "closed")

    with pytest.raises(ValueError):
        admin_phase4.validate_ticket_transition("closed", "in_progress")
    with pytest.raises(ValueError):
        admin_phase4.validate_ticket_transition("closed", "resolved")
    with pytest.raises(ValueError):
        admin_phase4.validate_ticket_transition("open", "bogus")


def test_compute_sla_badge():
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    assert admin_phase4.compute_sla_badge(now - timedelta(hours=5), "open", now=now)["state"] == "ok"
    assert admin_phase4.compute_sla_badge(now - timedelta(hours=30), "in_progress", now=now)["state"] == "due_soon"
    assert admin_phase4.compute_sla_badge(now - timedelta(hours=72), "new", now=now)["state"] == "overdue"
    assert admin_phase4.compute_sla_badge(now - timedelta(hours=90), "resolved", now=now)["state"] == "closed"
    assert admin_phase4.compute_sla_badge(now - timedelta(hours=90), "closed", now=now)["state"] == "closed"
    assert admin_phase4.compute_sla_badge(now - timedelta(hours=90), "converted", now=now)["state"] == "closed"


def test_strip_internal_fields():
    raw = {
        "id": "123",
        "title": "Hello",
        "internal_notes": [{"body": "secret"}],
        "assigned_to": "uuid-admin",
        "admin_note": "private note",
    }
    cleaned = admin_phase4.strip_internal_fields(raw)
    assert cleaned == {"id": "123", "title": "Hello"}
    assert "internal_notes" not in cleaned
    assert "assigned_to" not in cleaned
    assert "admin_note" not in cleaned


def test_announcement_audience_targeting():
    assert admin_phase4.announcement_matches_user({"audience": "all"}, "Free", False) is True
    assert admin_phase4.announcement_matches_user({"audience": "free"}, "Free", False) is True
    assert admin_phase4.announcement_matches_user({"audience": "free"}, "Pro", False) is False
    assert admin_phase4.announcement_matches_user({"audience": "pro"}, "Pro", False) is True
    assert admin_phase4.announcement_matches_user({"audience": "business"}, "Business", False) is True
    assert admin_phase4.announcement_matches_user({"audience": "new_users"}, "Free", True) is True
    assert admin_phase4.announcement_matches_user({"audience": "new_users"}, "Business", False) is False


def test_announcement_schedule_with_controllable_now():
    base = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    row = {
        "starts_at": base + timedelta(hours=2),
        "ends_at": base + timedelta(hours=6),
        "archived_at": None,
    }
    # Before start
    assert admin_phase4.announcement_is_active(row, now=base) is False
    # Active window
    assert admin_phase4.announcement_is_active(row, now=base + timedelta(hours=3)) is True
    # Expired
    assert admin_phase4.announcement_is_active(row, now=base + timedelta(hours=6)) is False
    # Archived
    archived = {**row, "archived_at": base + timedelta(hours=3)}
    assert admin_phase4.announcement_is_active(archived, now=base + timedelta(hours=3)) is False


# ---------------------------------------------------------------------------
# Endpoint tests
# ---------------------------------------------------------------------------


def test_inquiry_workflow_rejects_invalid_transition_with_422():
    iid = uuid4()
    session = _FakeSession(
        one_results=[
            {
                "id": iid,
                "user_id": uuid4(),
                "status": "Approved",
                "workflow_status": "converted",
                "handled": True,
                "assigned_to": None,
                "internal_notes": [],
                "response": None,
                "created_at": datetime.now(UTC),
                "sla_due_at": None,
            }
        ]
    )
    client = _client_as(_make_user(admin_role="support"))
    with patch.object(admin_phase4, "db", _fake_db_factory(session)):
        resp = client.patch(
            f"/api/v1/admin/inquiries/{iid}/workflow",
            json={"workflow_status": "new"},
        )
    assert resp.status_code == 422


def test_approve_grant_requires_step_up_and_admin_role():
    iid = uuid4()
    # support role rejected with 403
    client = _client_as(_make_user(admin_role="support"))
    resp = client.post(
        f"/api/v1/admin/inquiries/{iid}/approve-grant",
        json={"seats": 10, "days": 30},
    )
    assert resp.status_code == 403

    # admin without step-up rejected with 403 step_up_required
    session = _FakeSession(one_results=[{"admin_step_up_at": None}])
    client = _client_as(_make_user(admin_role="admin"))
    with patch.object(admin_phase4, "db", _fake_db_factory(session)):
        resp = client.post(
            f"/api/v1/admin/inquiries/{iid}/approve-grant",
            json={"seats": 10, "days": 30},
        )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "step_up_required"


def test_ticket_workflow_invalid_transition_and_internal_note_isolation():
    tid = uuid4()
    # Invalid transition closed -> in_progress rejected with 422
    session_bad = _FakeSession(
        one_results=[
            {
                "id": tid,
                "user_id": uuid4(),
                "status": "closed",
                "priority": "normal",
                "assigned_to": None,
                "internal_notes": [],
                "first_response_at": None,
                "created_at": datetime.now(UTC),
                "sla_due_at": None,
            }
        ]
    )
    client = _client_as(_make_user(admin_role="support"))
    with patch.object(admin_phase4, "db", _fake_db_factory(session_bad)):
        resp = client.patch(
            f"/api/v1/admin/tickets/{tid}/workflow",
            json={"status": "in_progress"},
        )
    assert resp.status_code == 422

    # Valid internal_note only -> must NOT insert into ticket_replies
    session_ok = _FakeSession(
        one_results=[
            {
                "id": tid,
                "user_id": uuid4(),
                "status": "open",
                "priority": "normal",
                "assigned_to": None,
                "internal_notes": [],
                "first_response_at": None,
                "created_at": datetime.now(UTC),
                "sla_due_at": None,
            },
            {
                "id": tid,
                "user_id": uuid4(),
                "status": "open",
                "priority": "high",
                "assigned_to": None,
                "internal_notes": [{"body": "internal only"}],
                "first_response_at": None,
                "created_at": datetime.now(UTC),
                "updated_at": datetime.now(UTC),
                "sla_due_at": None,
            },
        ]
    )
    with patch.object(admin_phase4, "db", _fake_db_factory(session_ok)):
        resp = client.patch(
            f"/api/v1/admin/tickets/{tid}/workflow",
            json={"priority": "high", "internal_note": "internal only"},
        )
    assert resp.status_code == 200
    assert not any("INSERT INTO public.ticket_replies" in sql for sql, _ in session_ok.queries)


def test_canned_responses_crud_and_rbac():
    cid = uuid4()
    # viewer cannot read canned responses
    viewer = _client_as(_make_user(admin_role="viewer"))
    assert viewer.get("/api/v1/admin/canned-responses").status_code == 403

    # support can read, cannot create/delete
    support_session = _FakeSession(rows_results=[[{"id": str(cid), "title": "Hi", "category": "general", "body": "Hello"}]])
    support = _client_as(_make_user(admin_role="support"))
    with patch.object(admin_phase4, "db", _fake_db_factory(support_session)):
        assert support.get("/api/v1/admin/canned-responses").status_code == 200
    assert support.post("/api/v1/admin/canned-responses", json={"title": "T", "body": "B"}).status_code == 403
    assert support.delete(f"/api/v1/admin/canned-responses/{cid}").status_code == 403

    # admin can create and delete
    admin_session = _FakeSession(
        one_results=[{"id": str(cid), "title": "T", "category": "general", "body": "B"}]
    )
    admin = _client_as(_make_user(admin_role="admin"))
    with patch.object(admin_phase4, "db", _fake_db_factory(admin_session)):
        resp = admin.post("/api/v1/admin/canned-responses", json={"title": "T", "body": "B"})
    assert resp.status_code == 201


def test_active_announcements_user_filtering_and_no_internal_fields():
    now = datetime.now(UTC)
    session = _FakeSession(
        one_results=[{"plan": "Pro", "created_at": now - timedelta(days=2)}],
        rows_results=[
            [
                {
                    "id": str(uuid4()),
                    "title": "For Pro",
                    "body": "Pro feature",
                    "severity": "info",
                    "delivery": "both",
                    "audience": "pro",
                    "pinned": True,
                    "starts_at": now - timedelta(hours=1),
                    "ends_at": now + timedelta(hours=5),
                    "archived_at": None,
                    "created_at": now,
                    "internal_notes": [{"secret": True}],
                },
                {
                    "id": str(uuid4()),
                    "title": "For Free Only",
                    "body": "Free only",
                    "severity": "info",
                    "delivery": "banner",
                    "audience": "free",
                    "pinned": False,
                    "starts_at": None,
                    "ends_at": None,
                    "archived_at": None,
                    "created_at": now,
                },
                {
                    "id": str(uuid4()),
                    "title": "New Users",
                    "body": "Welcome!",
                    "severity": "success",
                    "delivery": "in_app",
                    "audience": "new_users",
                    "pinned": False,
                    "starts_at": None,
                    "ends_at": None,
                    "archived_at": None,
                    "created_at": now,
                },
            ]
        ],
    )
    client = _client_as(_make_user(role="user", admin_role=None))
    with patch.object(admin_phase4, "db", _fake_db_factory(session)):
        resp = client.get("/api/v1/announcements/active")
    assert resp.status_code == 200
    items = resp.json()["items"]
    titles = [item["title"] for item in items]
    assert "For Pro" in titles
    assert "New Users" in titles
    assert "For Free Only" not in titles
    for item in items:
        assert "internal_notes" not in item
        assert "assigned_to" not in item
        assert "admin_note" not in item


# ---------------------------------------------------------------------------
# Migration 033 AST check
# ---------------------------------------------------------------------------


def test_migration_033_ast_contract():
    source = MIGRATION_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    constants: dict[str, str] = {}
    functions: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                    constants[target.id] = node.value.value
        elif isinstance(node, ast.FunctionDef):
            functions.add(node.name)

    assert constants.get("revision") == "033"
    assert constants.get("down_revision") == "032"
    assert "upgrade" in functions
    assert "downgrade" in functions
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "documind_app" in source
    assert "documind_web" in source
    assert "SET documind.operation" not in source
