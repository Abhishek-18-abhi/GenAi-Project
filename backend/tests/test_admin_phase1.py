"""Phase 1 backend tests: RBAC, step-up auth, TOTP MFA, audit hardening, migration 030."""

from __future__ import annotations

import ast
import os
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from argon2 import PasswordHasher
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import admin_rbac, collaboration
from app.core import admin_auth
from app.core.security import user as get_current_user
from app.main import app

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "030_admin_rbac_mfa.py"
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
# RBAC matrix tests
# ---------------------------------------------------------------------------


def test_rbac_matrix_unit():
    with pytest.raises(HTTPException) as exc:
        admin_auth.require_admin_role(None, "viewer")
    assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        admin_auth.require_admin_role(_make_user(role="user", admin_role=None), "viewer")
    assert exc.value.status_code == 403

    # Legacy admin with null admin_role defaults to owner
    assert admin_auth.effective_admin_role(_make_user(role="admin", admin_role=None)) == "owner"

    roles = ["viewer", "support", "admin", "owner"]
    for idx, actual in enumerate(roles):
        u = _make_user(role="admin", admin_role=actual)
        for req_idx, required in enumerate(roles):
            if idx >= req_idx:
                assert admin_auth.require_admin_role(u, required) == actual
            else:
                with pytest.raises(HTTPException) as exc:
                    admin_auth.require_admin_role(u, required)
                assert exc.value.status_code == 403


def test_admin_idle_timeout():
    stale = datetime.now(UTC) - timedelta(minutes=31)
    u = _make_user(role="admin", admin_role="owner", last_active_at=stale)
    with pytest.raises(HTTPException) as exc:
        admin_auth.require_admin_role(u, "viewer")
    assert exc.value.status_code == 401


def test_rbac_endpoints_anon_nonadmin_viewer_support_owner():
    # Anonymous -> 401
    client = _client_as(None)
    assert client.get("/api/v1/admin/team").status_code == 401
    assert client.get("/api/v1/admin/notifications").status_code == 401
    assert client.get("/api/v1/admin/search?q=alice").status_code == 401

    # Non-admin -> 403
    client = _client_as(_make_user(role="user", admin_role=None))
    assert client.get("/api/v1/admin/team").status_code == 403
    assert client.get("/api/v1/admin/notifications").status_code == 403

    # Viewer cannot access support notifications or owner team list
    client = _client_as(_make_user(role="admin", admin_role="viewer"))
    assert client.get("/api/v1/admin/team").status_code == 403
    assert client.get("/api/v1/admin/notifications").status_code == 403

    # Support can access notifications but not owner team list
    fake = _FakeSession(one_results=[{"open_count": 3, "new_count": 1}, {"open_count": 2}])
    client = _client_as(_make_user(role="admin", admin_role="support"))
    with patch.object(admin_rbac, "db", _fake_db_factory(fake)):
        resp = client.get("/api/v1/admin/notifications")
        assert resp.status_code == 200
        assert resp.json() == {
            "open_tickets": 3,
            "new_tickets": 1,
            "open_inquiries": 2,
            "total": 5,
        }
    assert client.get("/api/v1/admin/team").status_code == 403


# ---------------------------------------------------------------------------
# Step-up authentication tests
# ---------------------------------------------------------------------------


def test_step_up_required_and_success():
    u = _make_user(role="admin", admin_role="owner")
    with pytest.raises(HTTPException) as exc:
        admin_auth.require_step_up(u, None)
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "step_up_required"

    expired = datetime.now(UTC) - timedelta(seconds=601)
    with pytest.raises(HTTPException) as exc:
        admin_auth.require_step_up(u, expired)
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "step_up_required"

    fresh = datetime.now(UTC) - timedelta(seconds=60)
    admin_auth.require_step_up(u, fresh)


def test_viewer_search_and_ticket_thread_respect_support_access():
    client = _client_as(_make_user(admin_role="viewer"))
    fake = _FakeSession()
    with patch.object(admin_rbac, "db", _fake_db_factory(fake)):
        response = client.get("/api/v1/admin/search?q=alice")
        assert response.status_code == 200
        assert response.json() == {"users": [], "tickets": [], "inquiries": []}
        assert len(fake.queries) == 1
    with patch.object(collaboration, "db", _fake_db_factory(fake)):
        assert client.get(f"/api/v1/tickets/{uuid4()}/replies").status_code == 404
        assert fake.queries[-1][1]["admin"] is False


def test_step_up_endpoint_password_and_mfa_disable_guard():
    pw = "CorrectHorseBatteryStaple!"
    pw_hash = PasswordHasher().hash(pw)
    u = _make_user(role="admin", admin_role="owner")
    client = _client_as(u)

    assert client.post("/api/v1/admin/step-up", json={"code": "123456"}).status_code == 422
    fake_step = _FakeSession(one_results=[{"password_hash": pw_hash}])
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_step)):
        resp = client.post("/api/v1/admin/step-up", json={"password": pw})
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "expires_in_seconds": 600}

    # Removed MFA routes return 404
    for path in ("/api/v1/admin/mfa/status", "/api/v1/admin/mfa/enroll", "/api/v1/admin/mfa/verify", "/api/v1/admin/mfa/disable"):
        method = client.get if path.endswith("status") else client.post
        assert method(path).status_code == 404


# ---------------------------------------------------------------------------
# TOTP & recovery code tests
# ---------------------------------------------------------------------------


def test_totp_and_encryption_and_recovery_codes():
    secret = admin_auth.generate_totp_secret()
    assert len(secret) >= 26
    uri = admin_auth.totp_uri(secret, "owner@example.com")
    assert uri.startswith("otpauth://totp/")
    assert secret in uri

    now = 1_700_000_000.0
    code = admin_auth.generate_totp_code(secret, now=now)
    assert len(code) == 6 and code.isdigit()
    assert admin_auth.verify_totp(secret, code, now=now) is True
    assert admin_auth.verify_totp(secret, code, now=now + 30) is True
    assert admin_auth.verify_totp(secret, code, now=now + 120) is False
    assert admin_auth.verify_totp(secret, "000000" if code != "000000" else "999999", now=now) is False
    assert admin_auth.verify_totp(secret, "abc", now=now) is False

    enc = admin_auth.encrypt_secret(secret)
    assert enc.startswith("v1:")
    assert secret not in enc
    assert admin_auth.decrypt_secret(enc) == secret

    tampered = enc[:-2] + ("AA" if enc[-2:] != "AA" else "BB")
    with pytest.raises(ValueError):
        admin_auth.decrypt_secret(tampered)

    recovery_codes = admin_auth.generate_recovery_codes(8)
    assert len(recovery_codes) == 8
    hashes = [admin_auth.hash_recovery_code(c) for c in recovery_codes]
    target = recovery_codes[0]

    ok, remaining = admin_auth.verify_and_consume_recovery_code(hashes, target)
    assert ok is True
    assert len(remaining) == 7

    # Single-use: second attempt fails
    ok2, remaining2 = admin_auth.verify_and_consume_recovery_code(remaining, target)
    assert ok2 is False
    assert len(remaining2) == 7


# ---------------------------------------------------------------------------
# Team role change guards
# ---------------------------------------------------------------------------


def test_team_role_change_guards():
    owner_id = uuid4()
    other_id = uuid4()
    owner = _make_user(id=owner_id, role="admin", admin_role="owner")
    client = _client_as(owner)
    fresh = datetime.now(UTC)

    # Cannot demote self
    fake_self = _FakeSession(
        one_results=[
            {"admin_step_up_at": fresh},
            {"id": owner_id, "email": "owner@example.com", "role": "admin", "admin_role": "owner", "suspended": False},
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_self)):
        resp = client.patch(f"/api/v1/admin/team/{owner_id}/role", json={"admin_role": "admin"})
        assert resp.status_code == 403

    # Cannot demote last owner
    fake_last = _FakeSession(
        one_results=[
            {"admin_step_up_at": fresh},
            {"id": other_id, "email": "other@example.com", "role": "admin", "admin_role": "owner", "suspended": False},
            {"cnt": 1},
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_last)):
        resp = client.patch(f"/api/v1/admin/team/{other_id}/role", json={"admin_role": "support"})
        assert resp.status_code == 409

    # Valid demotion revokes sessions and writes audit entry
    fake_ok = _FakeSession(
        one_results=[
            {"admin_step_up_at": fresh},
            {"id": other_id, "email": "other@example.com", "role": "admin", "admin_role": "owner", "suspended": False},
            {"cnt": 2},
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_ok)):
        resp = client.patch(
            f"/api/v1/admin/team/{other_id}/role",
            json={"admin_role": "support", "reason": "rotation"},
        )
        assert resp.status_code == 200
        assert resp.json()["sessions_revoked"] is True
        sql_blob = " ".join(q for q, _ in fake_ok.queries)
        assert "DELETE FROM public.sessions" in sql_blob
        assert "INSERT INTO public.audit_logs" in sql_blob


# ---------------------------------------------------------------------------
# Privacy boundary & audit sanitization tests
# ---------------------------------------------------------------------------


def test_privacy_boundary_team_and_search_and_sanitize():
    sanitized = admin_auth.sanitize_audit_state(
        {
            "admin_role": "support",
            "password": "secret",
            "token": "jwt",
            "document_text": "confidential",
            "content": "chat body",
            "nested": {"secret": "hidden", "ok": True},
        }
    )
    assert sanitized == {"admin_role": "support", "nested": {"ok": True}}
    assert admin_auth.mask_email_hint("alice@example.com") == "a***@example.com"

    owner = _make_user(role="admin", admin_role="owner")
    client = _client_as(owner)

    fake_team = _FakeSession(
        rows_results=[
            [
                {
                    "id": uuid4(),
                    "name": "Alice",
                    "email": "alice@example.com",
                    "admin_role": "owner",
                    "admin_mfa_enabled": True,
                    "last_active_at": None,
                }
            ]
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_team)):
        resp = client.get("/api/v1/admin/team")
        assert resp.status_code == 200
        item = resp.json()["items"][0]
        assert item["email"] == "a***@example.com"
        assert "alice@example.com" not in resp.text

    fake_search = _FakeSession(
        rows_results=[
            [{"id": uuid4(), "name": "Bob", "email": "bob@example.com", "role": "user", "suspended": False}],
            [{"id": uuid4(), "subject": "Billing", "status": "open", "priority": "normal", "created_at": None, "email": "bob@example.com"}],
            [{"id": uuid4(), "organization": "Acme", "handled": False, "created_at": None, "email": "bob@example.com"}],
        ]
    )
    with patch.object(admin_rbac, "db", _fake_db_factory(fake_search)):
        resp = client.get("/api/v1/admin/search?q=bob")
        assert resp.status_code == 200
        body = resp.json()
        assert body["users"][0]["email"] == "b***@example.com"
        assert "bob@example.com" not in resp.text
        sql_blob = " ".join(q.lower() for q, _ in fake_search.queries)
        assert "documents" not in sql_blob
        assert "messages" not in sql_blob
        assert "conversations" not in sql_blob


# ---------------------------------------------------------------------------
# Migration 030 AST & audit immutability checks
# ---------------------------------------------------------------------------


def test_migration_030_ast_and_audit_immutability():
    source = MIGRATION_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assignments = {
        target.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name) and target.id in {"revision", "down_revision"}
    }
    assert assignments.get("revision") == "030"
    assert assignments.get("down_revision") == "029"

    func_names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"upgrade", "downgrade"}.issubset(func_names)

    assert "dm_audit_immutable" in source
    assert "REVOKE UPDATE, DELETE ON public.audit_logs" in source
    assert "audit_logs is append-only" in source
    assert re.search(r"\bSET\s+documind\.", source, flags=re.IGNORECASE) is None
