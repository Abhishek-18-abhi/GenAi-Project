"""Phase 2 backend tests: dashboard KPIs, user detail, internal notes, reveal-email, bulk ops, migration 031."""

from __future__ import annotations

import ast
import os
import re
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import admin_phase2
from app.core.security import user as get_current_user
from app.main import app

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "031_admin_phase2_notes.py"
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
        return {}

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


def _make_user(role: str = "admin", admin_role: str | None = "viewer", **extra):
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
def _clear_overrides(monkeypatch):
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
# Pure helper tests: compute_period_delta & safe_csv_value
# ---------------------------------------------------------------------------


def test_compute_period_delta_math():
    assert admin_phase2.compute_period_delta(0, 0) == {
        "current": 0,
        "previous": 0,
        "delta_pct": 0.0,
    }
    assert admin_phase2.compute_period_delta(5, 0) == {
        "current": 5,
        "previous": 0,
        "delta_pct": None,
    }
    assert admin_phase2.compute_period_delta(150, 100) == {
        "current": 150,
        "previous": 100,
        "delta_pct": 50.0,
    }
    assert admin_phase2.compute_period_delta(75, 100) == {
        "current": 75,
        "previous": 100,
        "delta_pct": -25.0,
    }
    assert admin_phase2.compute_period_delta(1, 3)["delta_pct"] == -66.67


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("=SUM(A1:A2)", "'=SUM(A1:A2)"),
        ("+1+1", "'+1+1"),
        ("-cmd|'/c calc'!A0", "'-cmd|'/c calc'!A0"),
        ("@SUM(1+1)", "'@SUM(1+1)"),
        ("  =cmd", "'  =cmd"),
        ("\t=1", "'\t=1"),
        ("\r+1", "'\r+1"),
        ("\uff1dSUM(1)", "'\uff1dSUM(1)"),
        ("normal text", "normal text"),
        ("", ""),
        (None, ""),
        (42, "42"),
    ],
)
def test_safe_csv_value_neutralization(raw, expected):
    assert admin_phase2.safe_csv_value(raw) == expected


# ---------------------------------------------------------------------------
# KPI date validation & response structure
# ---------------------------------------------------------------------------


def test_kpis_date_validation():
    viewer = _make_user(role="admin", admin_role="viewer")
    client = _client_as(viewer)

    # Only one of start/end
    assert client.get("/api/v1/admin/dashboard/kpis?start=2026-01-01").status_code == 422
    assert client.get("/api/v1/admin/dashboard/kpis?end=2026-01-10").status_code == 422

    # end < start
    assert (
        client.get(
            "/api/v1/admin/dashboard/kpis?start=2026-02-10&end=2026-02-01"
        ).status_code
        == 422
    )

    # > 366 days span (367 inclusive days -> diff = 366)
    assert (
        client.get(
            "/api/v1/admin/dashboard/kpis?start=2025-01-01&end=2026-01-02"
        ).status_code
        == 422
    )


def test_kpis_success_and_privacy_boundary():
    viewer = _make_user(role="admin", admin_role="viewer")
    client = _client_as(viewer)
    fake = _FakeSession(
        one_results=[
            {
                "total_users": 120,
                "prev_total_users": 100,
                "new_regs": 20,
                "prev_new_regs": 10,
                "dau": 12,
                "prev_dau": 10,
                "wau": 40,
                "prev_wau": 32,
                "mau": 80,
                "prev_mau": 64,
                "plan_free": 100,
                "plan_pro": 15,
                "plan_business": 5,
            },
            {
                "docs_curr": 50,
                "docs_prev": 25,
                "q_curr": 200,
                "q_prev": 100,
                "act_curr": 15,
                "act_prev": 5,
            },
            {
                "open_tickets": 4,
                "oldest_ticket_age_hours": 18.5,
                "first_response_hours": 3.25,
            },
        ],
        rows_results=[
            [{"status": "New", "cnt": 2}, {"status": "Resolved", "cnt": 5}],
            [{"dt": date(2026, 1, 1), "cnt": 3}],
            [{"dt": date(2026, 1, 1), "cnt": 7}],
        ],
    )
    with (
        patch.object(admin_phase2, "db", _fake_db_factory(fake)),
        patch.object(admin_phase2.settings, "billing_enabled", False),
    ):
        resp = client.get(
            "/api/v1/admin/dashboard/kpis?start=2026-01-01&end=2026-01-03"
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["billing_enabled"] is False
    assert data["billing_notice"] is not None
    assert data["kpis"]["free_to_paid_conversions"]["current"] == 0
    assert data["kpis"]["new_registrations"]["delta_pct"] == 100.0
    assert data["kpis"]["plan_distribution"] == {"Free": 100, "Pro": 15, "Business": 5}
    assert data["kpis"]["open_tickets"] == 4
    assert data["kpis"]["oldest_ticket_age_hours"] == 18.5
    assert data["kpis"]["ticket_first_response_hours"] == 3.25
    assert data["kpis"]["inquiries_by_status"] == {"New": 2, "Resolved": 5}
    assert len(data["series"]["registrations"]) == 3
    assert len(data["series"]["active_users"]) == 3
    assert len(data["series"]["plan_stack"]) == 3

    sql_blob = " ".join(q.lower() for q, _ in fake.queries)
    assert "select content" not in sql_blob
    assert "raw_text" not in sql_blob
    assert "document_text" not in sql_blob


# ---------------------------------------------------------------------------
# RBAC matrix & step-up enforcement
# ---------------------------------------------------------------------------


def test_rbac_matrix_phase2_endpoints():
    uid = str(uuid4())
    # Anonymous -> 401
    anon = _client_as(None)
    assert anon.get("/api/v1/admin/dashboard/kpis").status_code == 401
    assert anon.get(f"/api/v1/admin/users/{uid}/detail").status_code == 401
    assert anon.post(f"/api/v1/admin/users/{uid}/notes", json={"body": "hi"}).status_code == 401
    assert anon.post(f"/api/v1/admin/users/{uid}/reveal-email").status_code == 401
    assert anon.post("/api/v1/admin/users/bulk/export", json={"user_ids": [uid]}).status_code == 401
    assert (
        anon.post(
            "/api/v1/admin/users/bulk/temp-pro",
            json={"user_ids": [uid], "days": 7, "reason": "test"},
        ).status_code
        == 401
    )

    # Non-admin -> 403
    regular = _client_as(_make_user(role="user", admin_role=None))
    assert regular.get("/api/v1/admin/dashboard/kpis").status_code == 403
    assert regular.get(f"/api/v1/admin/users/{uid}/detail").status_code == 403
    assert regular.post(f"/api/v1/admin/users/{uid}/notes", json={"body": "hi"}).status_code == 403
    assert regular.post(f"/api/v1/admin/users/{uid}/reveal-email").status_code == 403
    assert (
        regular.post("/api/v1/admin/users/bulk/export", json={"user_ids": [uid]}).status_code
        == 403
    )
    assert (
        regular.post(
            "/api/v1/admin/users/bulk/temp-pro",
            json={"user_ids": [uid], "days": 7, "reason": "test"},
        ).status_code
        == 403
    )

    # Viewer cannot post notes, reveal email, or bulk temp-pro
    viewer = _client_as(_make_user(role="admin", admin_role="viewer"))
    assert viewer.post(f"/api/v1/admin/users/{uid}/notes", json={"body": "hi"}).status_code == 403
    assert viewer.post(f"/api/v1/admin/users/{uid}/reveal-email").status_code == 403
    assert (
        viewer.post(
            "/api/v1/admin/users/bulk/temp-pro",
            json={"user_ids": [uid], "days": 7, "reason": "test"},
        ).status_code
        == 403
    )

    # Support can post notes but cannot reveal email or bulk temp-pro
    support = _client_as(_make_user(role="admin", admin_role="support"))
    assert support.post(f"/api/v1/admin/users/{uid}/reveal-email").status_code == 403
    assert (
        support.post(
            "/api/v1/admin/users/bulk/temp-pro",
            json={"user_ids": [uid], "days": 7, "reason": "test"},
        ).status_code
        == 403
    )


def test_step_up_required_on_reveal_email_and_bulk_temp_pro():
    target_id = uuid4()
    admin_id = uuid4()
    admin_user = _make_user(id=admin_id, role="admin", admin_role="admin")
    client = _client_as(admin_user)

    # Without step-up -> 403 step_up_required
    fake_no_step = _FakeSession(one_results=[{"admin_step_up_at": None}])
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_no_step)):
        r1 = client.post(f"/api/v1/admin/users/{target_id}/reveal-email")
    assert r1.status_code == 403
    assert r1.json()["detail"]["code"] == "step_up_required"

    fake_no_step2 = _FakeSession(one_results=[{"admin_step_up_at": None}])
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_no_step2)):
        r2 = client.post(
            "/api/v1/admin/users/bulk/temp-pro",
            json={"user_ids": [str(target_id)], "days": 14, "reason": "support"},
        )
    assert r2.status_code == 403
    assert r2.json()["detail"]["code"] == "step_up_required"

    # Expired step-up -> 403
    expired = datetime.now(UTC) - timedelta(seconds=601)
    fake_expired = _FakeSession(one_results=[{"admin_step_up_at": expired}])
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_expired)):
        r3 = client.post(f"/api/v1/admin/users/{target_id}/reveal-email")
    assert r3.status_code == 403
    assert r3.json()["detail"]["code"] == "step_up_required"

    # Fresh step-up on reveal-email -> 200 and writes audit log
    fresh = datetime.now(UTC)
    fake_reveal = _FakeSession(
        one_results=[
            {"admin_step_up_at": fresh},
            {"id": target_id, "email": "alice@example.com"},
        ]
    )
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_reveal)):
        r4 = client.post(f"/api/v1/admin/users/{target_id}/reveal-email")
    assert r4.status_code == 200
    assert r4.json() == {"id": str(target_id), "email": "alice@example.com"}
    assert any("audit_logs" in q for q, _ in fake_reveal.queries)

    # Fresh step-up on bulk/temp-pro skips self & admin, grants regular user
    other_admin = uuid4()
    regular_user = uuid4()
    fake_bulk = _FakeSession(
        one_results=[
            {"admin_step_up_at": fresh},
            {"id": other_admin, "role": "admin", "plan": "Free"},
            {"id": regular_user, "role": "user", "plan": "Free"},
            {"status": "ok"},
        ]
    )
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_bulk)):
        r5 = client.post(
            "/api/v1/admin/users/bulk/temp-pro",
            json={
                "user_ids": [str(admin_id), str(other_admin), str(regular_user)],
                "days": 30,
                "reason": "beta trial",
            },
        )
    assert r5.status_code == 200
    assert r5.json()["granted"] == [str(regular_user)]
    assert set(r5.json()["skipped"]) == {str(admin_id), str(other_admin)}
    assert any("audit_logs" in q for q, _ in fake_bulk.queries)


# ---------------------------------------------------------------------------
# User detail, notes, and bulk export privacy boundary tests
# ---------------------------------------------------------------------------


def test_user_detail_notes_and_export_privacy():
    uid = uuid4()
    support_user = _make_user(role="admin", admin_role="support")
    client = _client_as(support_user)

    fake_detail = _FakeSession(
        one_results=[
            {
                "id": uid,
                "name": "Alice",
                "email": "alice@example.com",
                "plan": "Free",
                "complimentary": False,
                "verified": True,
                "created_at": datetime.now(UTC),
                "last_active_at": datetime.now(UTC),
                "suspended": False,
                "period_end": None,
                "role": "user",
                "active_sessions_count": 2,
                "workspaces_count": 1,
            },
            {"documents": 4, "questions": 19, "storage_bytes": 2048},
        ],
        rows_results=[
            [],  # grants
            [{"id": uuid4(), "subject": "Login help", "status": "open", "priority": "normal", "created_at": None}],
            [{"id": uuid4(), "organization": "Acme", "team_size": 10, "handled": False, "status": "New", "created_at": None}],
            [],  # audit
            [{"id": uuid4(), "body": "Verified ID", "author_id": support_user["id"], "author_name": "Support", "created_at": None}],
        ],
    )
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_detail)):
        resp = client.get(f"/api/v1/admin/users/{uid}/detail")
    assert resp.status_code == 200
    body = resp.json()
    assert body["profile"]["email"] == "a***@example.com"
    assert "alice@example.com" not in resp.text
    assert body["usage"] == {"pdfs": 4, "questions": 19, "storage_bytes": 2048}
    assert body["profile"]["active_sessions_count"] == 2
    assert body["profile"]["workspaces_count"] == 1
    assert "message" not in body["tickets"][0]
    assert "message" not in body["inquiries"][0]
    sql_blob = " ".join(q.lower() for q, _ in fake_detail.queries)
    assert "ticket_replies" not in sql_blob
    assert "conversations" not in sql_blob
    assert "messages" not in sql_blob

    # Create internal note (support+)
    note_id = uuid4()
    fake_note = _FakeSession(
        one_results=[
            {"id": uid},
            {"id": note_id, "user_id": uid, "author_id": support_user["id"], "body": "Called customer", "created_at": None},
        ]
    )
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_note)):
        r_note = client.post(
            f"/api/v1/admin/users/{uid}/notes", json={"body": "Called customer"}
        )
    assert r_note.status_code == 200
    assert r_note.json()["note"]["body"] == "Called customer"
    assert any("audit_logs" in q for q, _ in fake_note.queries)

    # Bulk export neutralizes CSV formulas and masks emails by default
    fake_export = _FakeSession(
        rows_results=[
            [
                {
                    "id": uid,
                    "name": "=SUM(1+1)",
                    "email": "alice@example.com",
                    "plan": "Free",
                    "suspended": False,
                    "verified": True,
                    "created_at": "2026-01-01T00:00:00Z",
                    "last_active_at": None,
                }
            ]
        ]
    )
    with patch.object(admin_phase2, "db", _fake_db_factory(fake_export)):
        r_exp = client.post(
            "/api/v1/admin/users/bulk/export",
            json={"user_ids": [str(uid)], "mask_emails": True},
        )
    assert r_exp.status_code == 200
    csv_text = r_exp.json()["csv"]
    assert "'=SUM(1+1)" in csv_text
    assert "a***@example.com" in csv_text
    assert "alice@example.com" not in csv_text


# ---------------------------------------------------------------------------
# Migration 031 AST check
# ---------------------------------------------------------------------------


def test_migration_031_ast_and_rls():
    source = MIGRATION_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assignments = {
        target.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and target.id in {"revision", "down_revision"}
    }
    assert assignments.get("revision") == "031"
    assert assignments.get("down_revision") == "030"

    func_names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"upgrade", "downgrade"}.issubset(func_names)

    assert "admin_user_notes" in source
    assert "ENABLE ROW LEVEL SECURITY" in source
    assert "FORCE ROW LEVEL SECURITY" in source
    assert "REVOKE ALL ON public.admin_user_notes FROM PUBLIC" in source
    assert "DROP TABLE IF EXISTS public.admin_user_notes" in source
    assert re.search(r"\bSET\s+documind\.", source, flags=re.IGNORECASE) is None
