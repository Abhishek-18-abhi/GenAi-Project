"""Tests for active admin sessions, needs_attention KPIs, and effective_plan_limits."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import admin_phase2, admin_rbac
from app.core.security import user as get_current_user
from app.main import app
from app.services import plan_enforcement, usage_service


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


def _make_user(role: str = "admin", admin_role: str | None = "owner", **extra):
    return {
        "id": extra.pop("id", uuid4()),
        "sid": extra.pop("sid", uuid4()),
        "email": extra.pop("email", "owner@example.com"),
        "name": extra.pop("name", "Owner Admin"),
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
# GET /api/v1/admin/team/sessions
# ---------------------------------------------------------------------------


def test_list_admin_team_sessions_rbac_and_no_secrets():
    # Anonymous -> 401
    assert _client_as(None).get("/api/v1/admin/team/sessions").status_code == 401

    # Non-owner admin roles & standard user -> 403
    for role, admin_role in [
        ("user", None),
        ("admin", "viewer"),
        ("admin", "support"),
        ("admin", "admin"),
    ]:
        client = _client_as(_make_user(role=role, admin_role=admin_role))
        assert client.get("/api/v1/admin/team/sessions").status_code == 403

    # Owner -> 200, masked emails, is_current set, no tokens/hashes/nonce
    now = datetime.now(UTC)
    current_sid = uuid4()
    other_sid = uuid4()
    owner = _make_user(role="admin", admin_role="owner", sid=current_sid)
    fake = _FakeSession(
        rows_results=[
            [
                {
                    "id": current_sid,
                    "user_id": owner["id"],
                    "admin_name": "Owner One",
                    "email": "alice.owner@example.com",
                    "admin_role": "owner",
                    "label": "Chrome on Windows",
                    "user_agent": "Mozilla/5.0",
                    "ip_hint": "10.0.0.*",
                    "created_at": now - timedelta(hours=2),
                    "last_used_at": now - timedelta(minutes=1),
                    "expires_at": now + timedelta(days=7),
                },
                {
                    "id": other_sid,
                    "user_id": uuid4(),
                    "admin_name": "Support Two",
                    "email": "bob.support@example.com",
                    "admin_role": "support",
                    "label": "Safari on macOS",
                    "user_agent": "Safari/17",
                    "ip_hint": "192.168.1.*",
                    "created_at": now - timedelta(days=1),
                    "last_used_at": now - timedelta(minutes=15),
                    "expires_at": now + timedelta(days=6),
                },
            ]
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake)):
        resp = _client_as(owner).get("/api/v1/admin/team/sessions")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 2
    first, second = body["items"]
    assert first["id"] == str(current_sid)
    assert first["is_current"] is True
    assert first["email"] == "a***@example.com"
    assert second["id"] == str(other_sid)
    assert second["is_current"] is False
    assert second["email"] == "b***@example.com"

    forbidden_keys = {
        "access_token",
        "refresh_token",
        "token",
        "token_hash",
        "password_hash",
        "nonce",
        "secret",
    }
    for item in body["items"]:
        assert forbidden_keys.isdisjoint(item.keys())

    sql_blob = " ".join(q.lower() for q, _ in fake.queries)
    assert "nonce" not in sql_blob
    assert "password_hash" not in sql_blob
    assert "refresh_token" not in sql_blob


# ---------------------------------------------------------------------------
# DELETE /api/v1/admin/team/sessions/{sid}
# ---------------------------------------------------------------------------


def test_revoke_admin_team_session_step_up_404_and_audit():
    target_sid = uuid4()
    owner = _make_user(role="admin", admin_role="owner")

    # Non-owner -> 403
    assert (
        _client_as(_make_user(role="admin", admin_role="admin"))
        .delete(f"/api/v1/admin/team/sessions/{target_sid}")
        .status_code
        == 403
    )

    # Missing step-up -> 403 step_up_required
    fake_no_step = _FakeSession(one_results=[{"admin_step_up_at": None}])
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_no_step)):
        resp = _client_as(owner).delete(f"/api/v1/admin/team/sessions/{target_sid}")
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "step_up_required"

    # Non-admin or missing session -> 404
    recent_step = datetime.now(UTC) - timedelta(minutes=1)
    fake_non_admin = _FakeSession(
        one_results=[
            {"admin_step_up_at": recent_step},
            {"id": target_sid, "user_id": uuid4(), "role": "user", "admin_role": None},
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_non_admin)):
        resp = _client_as(owner).delete(f"/api/v1/admin/team/sessions/{target_sid}")
    assert resp.status_code == 404

    # Success -> 200, deletes session, calls write_admin_audit
    target_uid = uuid4()
    fake_ok = _FakeSession(
        one_results=[
            {"admin_step_up_at": recent_step},
            {
                "id": target_sid,
                "user_id": target_uid,
                "role": "admin",
                "admin_role": "support",
            },
        ]
    )
    audit_mock = AsyncMock()
    with (
        patch.object(admin_rbac, "db", _fake_db_factory(fake_ok)),
        patch.object(admin_rbac, "write_admin_audit", audit_mock),
    ):
        resp = _client_as(owner).delete(f"/api/v1/admin/team/sessions/{target_sid}")
    assert resp.status_code == 200
    assert resp.json() == {
        "ok": True,
        "id": str(target_sid),
        "revoked": True,
        "is_current": False,
    }
    assert any("delete from public.sessions" in q.lower() for q, _ in fake_ok.queries)
    audit_mock.assert_awaited_once()
    call_args = audit_mock.call_args
    assert call_args.args[3] == "admin.session.revoke"
    assert call_args.kwargs["target_id"] == str(target_sid)


# ---------------------------------------------------------------------------
# GET /api/v1/admin/dashboard/kpis -> needs_attention
# ---------------------------------------------------------------------------


def test_kpis_needs_attention_shape_and_privacy_boundary():
    viewer = _make_user(role="admin", admin_role="viewer")
    now = datetime.now(UTC)
    ticket_rows = [
        {
            "id": uuid4(),
            "subject": f"Ticket {i}",
            "category": "billing",
            "age_hours": 25.0 + i,
            "priority": "high",
        }
        for i in range(6)
    ]
    grant_rows = [
        {
            "user_id": uuid4(),
            "email": f"user{i}@example.com",
            "plan": "Pro",
            "period_end": now + timedelta(days=i + 1),
        }
        for i in range(6)
    ]
    inquiry_rows = [
        {
            "id": uuid4(),
            "organization": f"Acme {i}",
            "team_size": "10-50",
            "created_at": now - timedelta(days=i),
        }
        for i in range(6)
    ]
    fake = _FakeSession(
        one_results=[
            {
                "total_users": 50,
                "prev_total_users": 40,
                "new_regs": 10,
                "prev_new_regs": 5,
                "dau": 5,
                "prev_dau": 4,
                "wau": 15,
                "prev_wau": 12,
                "mau": 30,
                "prev_mau": 25,
                "plan_free": 40,
                "plan_pro": 8,
                "plan_business": 2,
                "suspended_accounts": 3,
            },
            {
                "docs_curr": 20,
                "docs_prev": 10,
                "q_curr": 100,
                "q_prev": 50,
                "act_curr": 7,
                "act_prev": 3,
            },
            {
                "open_tickets": 8,
                "oldest_ticket_age_hours": 48.0,
                "tickets_over_24h": 6,
                "first_response_hours": 4.5,
            },
            {
                "grants_expiring_7d": 6,
                "unassigned_inquiries": 6,
            },
        ],
        rows_results=[
            [{"status": "New", "cnt": 6}],
            [{"dt": date(2026, 1, 1), "cnt": 2}],
            [{"dt": date(2026, 1, 1), "cnt": 4}],
            ticket_rows,
            grant_rows,
            inquiry_rows,
        ],
    )
    with patch.object(admin_phase2, "db", _fake_db_factory(fake)):
        resp = _client_as(viewer).get(
            "/api/v1/admin/dashboard/kpis?start=2026-01-01&end=2026-01-03"
        )
    assert resp.status_code == 200
    na = resp.json()["needs_attention"]
    assert na["suspended_accounts"] == 3

    assert na["tickets_over_24h"]["count"] == 6
    assert len(na["tickets_over_24h"]["items"]) == 5
    assert set(na["tickets_over_24h"]["items"][0].keys()) == {
        "id",
        "subject",
        "category",
        "age_hours",
        "priority",
    }

    assert na["grants_expiring_7d"]["count"] == 6
    assert len(na["grants_expiring_7d"]["items"]) == 5
    assert na["grants_expiring_7d"]["items"][0]["email"] == "u***@example.com"
    assert set(na["grants_expiring_7d"]["items"][0].keys()) == {
        "user_id",
        "email",
        "plan",
        "period_end",
    }

    assert na["unassigned_inquiries"]["count"] == 6
    assert len(na["unassigned_inquiries"]["items"]) == 5
    assert set(na["unassigned_inquiries"]["items"][0].keys()) == {
        "id",
        "organization",
        "team_size",
        "created_at",
    }

    sql_blob = " ".join(q.lower() for q, _ in fake.queries)
    assert "chunks" not in sql_blob
    assert "document_pages" not in sql_blob
    assert "ticket_replies" in sql_blob  # only aggregate first response time
    assert "select body" not in sql_blob
    assert "select content" not in sql_blob


# ---------------------------------------------------------------------------
# usage_service.effective_plan_limits
# ---------------------------------------------------------------------------


def test_effective_plan_limits_override_default_and_error_fallback():
    fallback_row = {
        "name": "Pro",
        "monthly_documents": 100,
        "max_pages": 300,
        "max_mb": 42,  # simulates platform override already applied by SQL least()
    }

    # No override (defaults returned) -> preserves exact fallback_row
    with patch.object(
        plan_enforcement,
        "get_published_plan_limits",
        return_value=dict(plan_enforcement.DEFAULT_PLANS["Pro"]),
    ):
        result = usage_service.effective_plan_limits("Pro", fallback_row)
    assert result == fallback_row
    assert result is not fallback_row

    # Published override -> applies updated limits without mutating fallback_row
    override = dict(plan_enforcement.DEFAULT_PLANS["Pro"])
    override.update({"documents": 200, "pages_per_pdf": 450, "max_file_mb": 75})
    with patch.object(
        plan_enforcement,
        "get_published_plan_limits",
        return_value=override,
    ):
        result = usage_service.effective_plan_limits("Pro", fallback_row)
    assert result["monthly_documents"] == 200
    assert result["max_pages"] == 450
    assert result["max_mb"] == 75
    assert fallback_row["monthly_documents"] == 100

    # Exception -> safe fallback to exact fallback_row
    with patch.object(
        plan_enforcement,
        "get_published_plan_limits",
        side_effect=RuntimeError("cache failure"),
    ):
        result = usage_service.effective_plan_limits("Pro", fallback_row)
    assert result == fallback_row
