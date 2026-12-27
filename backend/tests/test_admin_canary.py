"""Phase A privacy lockdown regression test: canary strings must never leak via admin APIs."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import admin_phase2, admin_phase4, admin_plans_v2, admin_rbac
from app.core.admin_auth import ADMIN_ROLES, sanitize_audit_state
from app.core.security import user as get_current_user
from app.main import app

CANARY_STRINGS = (
    "CANARY-FILE-9x1.pdf",
    "CANARY-QUESTION",
    "CANARY-ANSWER",
    "CANARY-TITLE",
    "CANARY-SUMMARY",
    "CANARY-STUDY",
    "CANARY-WS",
    "CANARY-BOOKMARK",
    "CANARY-FOLDER",
)


def _assert_no_canaries(payload: object, context: str) -> None:
    serialized = json.dumps(payload, default=str) if not isinstance(payload, str) else payload
    for canary in CANARY_STRINGS:
        assert canary not in serialized, f"Canary {canary!r} leaked in {context}"


class _CanaryFakeSession:
    """Fake DB session returning rows populated with extra canary columns on forbidden keys."""

    def __init__(self, target_uid):
        self.target_uid = target_uid
        self.now = datetime.now(UTC)

    def _poison(self, row: dict) -> dict:
        poisoned = dict(row)
        poisoned.update(
            {
                "filename": "CANARY-FILE-9x1.pdf",
                "file_name": "CANARY-FILE-9x1.pdf",
                "question": "CANARY-QUESTION",
                "answer": "CANARY-ANSWER",
                "content": "CANARY-ANSWER",
                "chat_title": "CANARY-TITLE",
                "summary": "CANARY-SUMMARY",
                "study_note": "CANARY-STUDY",
                "workspace_name": "CANARY-WS",
                "bookmark": "CANARY-BOOKMARK",
                "folder_name": "CANARY-FOLDER",
                "password_hash": "$argon2id$CANARY-SECRET",
                "token": "CANARY-TOKEN",
            }
        )
        return poisoned

    async def one(self, sql: str, **params):
        low = sql.lower()
        if "dm_business_usage" in low:
            return self._poison({"documents": 3, "questions": 12, "storage_bytes": 4096})
        if "dm_business_accounts" in low:
            return self._poison(
                {
                    "id": self.target_uid,
                    "name": "Target User",
                    "email": "target@example.com",
                    "plan": "Pro",
                    "complimentary": False,
                    "verified": True,
                    "created_at": self.now - timedelta(days=10),
                    "last_active_at": self.now,
                    "suspended": False,
                    "period_end": self.now + timedelta(days=20),
                    "role": "user",
                    "active_sessions_count": 2,
                    "workspaces_count": 1,
                }
            )
        if "total_users" in low:
            return self._poison(
                {
                    "total_users": 10,
                    "prev_total_users": 8,
                    "new_regs": 2,
                    "prev_new_regs": 1,
                    "dau": 5,
                    "prev_dau": 4,
                    "wau": 8,
                    "prev_wau": 6,
                    "mau": 10,
                    "prev_mau": 8,
                    "plan_free": 7,
                    "plan_pro": 2,
                    "plan_business": 1,
                    "suspended_accounts": 0,
                }
            )
        if "docs_curr" in low:
            return self._poison(
                {
                    "docs_curr": 5,
                    "docs_prev": 3,
                    "q_curr": 20,
                    "q_prev": 10,
                    "act_curr": 2,
                    "act_prev": 1,
                }
            )
        if "open_tickets" in low:
            return self._poison(
                {
                    "open_tickets": 1,
                    "tickets_over_24h": 0,
                    "oldest_ticket_age_hours": 2.0,
                    "first_response_hours": 1.5,
                    "open_count": 1,
                    "new_count": 0,
                }
            )
        if "grants_expiring_7d" in low:
            return self._poison({"grants_expiring_7d": 0, "unassigned_inquiries": 0})
        if "active_grants" in low or "dm_subscription" in low:
            return self._poison(
                {
                    "active_grants": 2,
                    "expiring_7d": 1,
                    "expiring_30d": 1,
                    "free_count": 7,
                    "pro_count": 2,
                    "business_count": 1,
                }
            )
        return self._poison({"open_count": 1, "new_count": 0})

    async def rows(self, sql: str, **params):
        low = sql.lower()
        if "group by 1" in low or "as dt" in low:
            if "team_inquiries" in low:
                return [{"status": "New", "cnt": 1}]
            return []
        if "from public.dm_business_accounts()" in low and "period_end" in low:
            return [
                self._poison(
                    {
                        "user_id": self.target_uid,
                        "email": "target@example.com",
                        "plan": "Pro",
                        "period_end": self.now + timedelta(days=3),
                    }
                )
            ]
        if "from public.dm_business_accounts()" in low:
            return [
                self._poison(
                    {
                        "id": self.target_uid,
                        "name": "Target User",
                        "email": "target@example.com",
                        "plan": "Pro",
                        "suspended": False,
                        "verified": True,
                        "created_at": self.now - timedelta(days=10),
                        "last_active_at": self.now,
                    }
                )
            ]
        if "from public.users" in low and "admin_role" in low:
            return [
                self._poison(
                    {
                        "id": uuid4(),
                        "name": "Owner Admin",
                        "email": "owner@example.com",
                        "admin_role": "owner",
                        "admin_mfa_enabled": False,
                        "last_active_at": self.now,
                    }
                )
            ]
        if "from public.sessions" in low:
            return [
                self._poison(
                    {
                        "id": uuid4(),
                        "user_id": uuid4(),
                        "admin_name": "Owner Admin",
                        "email": "owner@example.com",
                        "admin_role": "owner",
                        "label": "Laptop",
                        "user_agent": "pytest",
                        "ip_hint": "127.0.0.*",
                        "created_at": self.now - timedelta(hours=1),
                        "last_used_at": self.now,
                        "expires_at": self.now + timedelta(days=1),
                    }
                )
            ]
        if "from public.users" in low:
            return [
                self._poison(
                    {
                        "id": self.target_uid,
                        "name": "Target User",
                        "email": "target@example.com",
                        "role": "user",
                        "suspended": False,
                    }
                )
            ]
        if "from public.support_tickets" in low:
            return [
                self._poison(
                    {
                        "id": uuid4(),
                        "subject": "Billing question",
                        "status": "open",
                        "priority": "normal",
                        "category": "billing",
                        "age_hours": 3.0,
                        "email": "target@example.com",
                        "created_at": self.now - timedelta(hours=3),
                    }
                )
            ]
        if "from public.team_inquiries" in low and "group by" in low:
            return [{"status": "New", "cnt": 1}]
        if "from public.team_inquiries" in low:
            return [
                self._poison(
                    {
                        "id": uuid4(),
                        "organization": "Acme Corp",
                        "team_size": "10-50",
                        "handled": False,
                        "status": "New",
                        "email": "target@example.com",
                        "created_at": self.now - timedelta(hours=2),
                    }
                )
            ]
        if "from public.audit_logs" in low:
            return [
                self._poison(
                    {
                        "id": 1,
                        "action": "user.note.create",
                        "actor_role": "support",
                        "result": "completed",
                        "reason": "routine",
                        "created_at": self.now,
                    }
                )
            ]
        if "from public.admin_user_notes" in low:
            return [
                self._poison(
                    {
                        "id": uuid4(),
                        "body": "Internal metadata note",
                        "author_id": uuid4(),
                        "author_name": "Support Agent",
                        "created_at": self.now,
                    }
                )
            ]
        if "from public.admin_announcements" in low:
            return [
                self._poison(
                    {
                        "id": uuid4(),
                        "title": "Maintenance Window",
                        "body": "Scheduled maintenance Sunday.",
                        "severity": "info",
                        "delivery": "banner",
                        "audience": "all",
                        "pinned": False,
                        "archived": False,
                        "starts_at": None,
                        "ends_at": None,
                        "created_at": self.now,
                        "updated_at": self.now,
                        "created_by": uuid4(),
                    }
                )
            ]
        if "from public.plan_versions" in low:
            return []
        if "from public.plan_drafts" in low:
            return []
        if "dm_subscription_history" in low:
            return []
        if "group by 1" in low or "as dt" in low:
            return []
        return []


def _fake_db_factory(session: _CanaryFakeSession):
    @asynccontextmanager
    async def _ctx(_uid=None):
        yield session

    return _ctx


def _make_user(role: str = "admin", admin_role: str | None = "owner", **extra):
    return {
        "id": extra.pop("id", uuid4()),
        "sid": extra.pop("sid", uuid4()),
        "email": extra.pop("email", "admin@example.com"),
        "name": extra.pop("name", "Admin User"),
        "role": role,
        "admin_role": admin_role,
        **extra,
    }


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


def test_sanitize_audit_state_strips_all_forbidden_keys():
    payload = {
        "action": "test.event",
        "filename": "CANARY-FILE-9x1.pdf",
        "file_name": "CANARY-FILE-9x1.pdf",
        "title": "CANARY-TITLE",
        "chat_title": "CANARY-TITLE",
        "summary": "CANARY-SUMMARY",
        "chunk": "CANARY-STUDY",
        "chunks": ["CANARY-STUDY"],
        "embedding": [0.1, 0.2],
        "annotation": "CANARY-BOOKMARK",
        "bookmark": "CANARY-BOOKMARK",
        "folder_name": "CANARY-FOLDER",
        "workspace_name": "CANARY-WS",
        "citation": "CANARY-FILE-9x1.pdf",
        "study_note": "CANARY-STUDY",
        "extract": "CANARY-ANSWER",
        "compare": "CANARY-ANSWER",
        "answer": "CANARY-ANSWER",
        "question": "CANARY-QUESTION",
        "content": "CANARY-ANSWER",
        "page_text": "CANARY-ANSWER",
        "nested": [
            {
                "filename": "CANARY-FILE-9x1.pdf",
                "keep_me": "safe-metadata",
            }
        ],
    }
    cleaned = sanitize_audit_state(payload)
    assert cleaned["action"] == "test.event"
    assert cleaned["nested"] == [{"keep_me": "safe-metadata"}]
    _assert_no_canaries(cleaned, "sanitize_audit_state")


def test_strip_internal_fields_removes_admin_only_keys():
    row = {
        "id": "ann-1",
        "body": "Public notice",
        "internal_notes": [{"body": "secret"}],
        "assigned_to": "owner-1",
        "admin_note": "internal triage note",
    }
    stripped = admin_phase4.strip_internal_fields(row)
    assert stripped == {"id": "ann-1", "body": "Public notice"}
    assert "internal_notes" not in stripped
    assert "assigned_to" not in stripped
    assert "admin_note" not in stripped


@pytest.mark.parametrize("admin_role", ADMIN_ROLES)
def test_admin_endpoints_never_leak_canaries(admin_role: str):
    target_uid = uuid4()
    fake_session = _CanaryFakeSession(target_uid)
    fake_db = _fake_db_factory(fake_session)
    app.dependency_overrides[get_current_user] = lambda: _make_user(
        role="admin", admin_role=admin_role
    )
    client = TestClient(app)

    endpoints = [
        ("GET", "/api/v1/admin/search?q=target", None),
        ("GET", f"/api/v1/admin/users/{target_uid}/detail", None),
        ("GET", "/api/v1/admin/dashboard/kpis", None),
        ("GET", "/api/v1/admin/team", None),
        ("GET", "/api/v1/admin/team/sessions", None),
        ("GET", "/api/v1/admin/notifications", None),
        ("GET", "/api/v1/admin/plans/published", None),
        ("GET", "/api/v1/admin/subscriptions/overview", None),
        ("GET", "/api/v1/admin/announcements/v2", None),
        (
            "POST",
            "/api/v1/admin/users/bulk/export",
            {"user_ids": [str(target_uid)], "mask_emails": True},
        ),
    ]

    with (
        patch.object(admin_phase2, "db", fake_db),
        patch.object(admin_rbac, "db", fake_db),
        patch.object(admin_plans_v2, "db", fake_db),
        patch.object(admin_phase4, "db", fake_db),
    ):
        for method, url, body in endpoints:
            if method == "GET":
                resp = client.get(url)
            else:
                resp = client.post(url, json=body)
            assert resp.status_code in (200, 403), (
                f"{admin_role} {method} {url} -> {resp.status_code}: {resp.text}"
            )
            _assert_no_canaries(resp.text, f"{admin_role} {method} {url}")


@pytest.mark.parametrize(
    "url",
    [
        "/api/v1/admin/search?q=x",
        "/api/v1/admin/dashboard/kpis",
        "/api/v1/admin/team",
        "/api/v1/admin/team/sessions",
        "/api/v1/admin/notifications",
        "/api/v1/admin/plans/published",
        "/api/v1/admin/subscriptions/overview",
        "/api/v1/admin/announcements/v2",
    ],
)
def test_admin_endpoints_deny_anonymous_and_non_admin(url: str):
    app.dependency_overrides.pop(get_current_user, None)
    anon_client = TestClient(app)
    assert anon_client.get(url).status_code == 401

    app.dependency_overrides[get_current_user] = lambda: _make_user(
        role="user", admin_role=None
    )
    user_client = TestClient(app)
    assert user_client.get(url).status_code == 403
