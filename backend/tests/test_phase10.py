"""Offline unit tests for Phase 10 security, privacy, status, admin monitoring, and migration 022."""

from __future__ import annotations

import ast
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from app.api.v1 import security
from app.main import app
from fastapi import HTTPException
from pydantic import ValidationError

MIGRATION_022 = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "022_phase10_security.py"
)


def _fake_request(ip: str = "192.168.10.25", ua: str = "DocuMindTest/1.0") -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(request_id="req-phase10-test"),
        headers={"x-forwarded-for": ip, "user-agent": ua},
        client=SimpleNamespace(host=ip),
    )


class _FakeNestedTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self, one_map=None, rows_map=None):
        self.one_map = one_map or {}
        self.rows_map = rows_map or {}
        self.executed: list[tuple[str, dict]] = []

    def begin_nested(self):
        return _FakeNestedTx()

    async def one(self, sql: str, **params):
        self.executed.append((sql, params))
        if callable(self.one_map):
            return self.one_map(sql, params)
        for key, value in self.one_map.items():
            if key in sql:
                return value
        return {}

    async def rows(self, sql: str, **params):
        self.executed.append((sql, params))
        if callable(self.rows_map):
            return self.rows_map(sql, params)
        for key, value in self.rows_map.items():
            if key in sql:
                return value
        return []

    async def execute(self, stmt, params=None):
        self.executed.append((str(stmt), params or {}))
        return SimpleNamespace(rowcount=1)


def _make_fake_db(session: _FakeSession):
    @asynccontextmanager
    async def _ctx(uid=None):
        yield session

    return _ctx


# ---------------------------------------------------------------------------
# Route registration check
# ---------------------------------------------------------------------------


def test_phase10_routes_registered() -> None:
    schema = app.openapi()
    routes = {
        (method.upper(), path)
        for path, ops in schema["paths"].items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    expected = {
        ("GET", "/api/v1/auth/sessions"),
        ("DELETE", "/api/v1/auth/sessions/{sid}"),
        ("POST", "/api/v1/auth/sessions/revoke-all"),
        ("GET", "/api/v1/auth/security-events"),
        ("GET", "/api/v1/auth/security-status"),
        ("GET", "/api/v1/account/export"),
        ("PATCH", "/api/v1/account/privacy"),
        ("GET", "/api/v1/status"),
        ("GET", "/api/v1/admin/monitoring"),
    }
    missing = expected - routes
    assert not missing, f"Missing Phase 10 routes: {sorted(missing)}"


# ---------------------------------------------------------------------------
# Validation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("days", [None, 0, 7, 30, 365, 3650])
def test_privacy_retention_days_valid(days: int | None) -> None:
    body = security.PrivacyUpdateBody(retention_days=days)
    assert body.retention_days == days


@pytest.mark.parametrize("bad_days", [-10, -1, 1, 6, 3651, 99999])
def test_privacy_retention_days_invalid(bad_days: int) -> None:
    with pytest.raises(ValidationError):
        security.PrivacyUpdateBody(retention_days=bad_days)


def test_privacy_prefs_allowlist_and_unknown_key_rejection() -> None:
    ok = security.PrivacyUpdateBody(
        privacy_prefs={"essential_only": True, "analytics_opt_in": False, "product_emails": False}
    )
    assert ok.privacy_prefs == {
        "essential_only": True,
        "analytics_opt_in": False,
        "product_emails": False,
    }
    with pytest.raises(ValidationError):
        security.PrivacyUpdateBody(privacy_prefs={"unknown_key": True})


# ---------------------------------------------------------------------------
# Session endpoints
# ---------------------------------------------------------------------------


def test_list_sessions_excludes_tokens_and_marks_current() -> None:
    uid, cur_sid, other_sid = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    fake_db = _FakeSession(
        rows_map={
            "FROM public.sessions": [
                {
                    "id": cur_sid,
                    "label": "Laptop",
                    "user_agent": "Mozilla/5.0",
                    "ip_hint": "192.168.*.*",
                    "created_at": now,
                    "last_used_at": now,
                    "expires_at": now,
                    "nonce": "should-never-appear",
                    "refresh_token": "secret-refresh",
                },
                {
                    "id": other_sid,
                    "label": "Phone",
                    "user_agent": "Safari",
                    "ip_hint": "10.0.*.*",
                    "created_at": now,
                    "last_used_at": None,
                    "expires_at": now,
                },
            ]
        }
    )
    u = {"id": uid, "sid": cur_sid, "role": "user", "email": "a@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        res = asyncio.run(security.list_sessions(u))

    assert res["count"] == 2
    by_id = {item["id"]: item for item in res["items"]}
    assert by_id[str(cur_sid)]["is_current"] is True
    assert by_id[str(other_sid)]["is_current"] is False
    for item in res["items"]:
        assert "nonce" not in item
        assert "refresh_token" not in item
        assert "access_token" not in item
        assert "password_hash" not in item


def test_revoke_foreign_session_returns_404() -> None:
    uid, cur_sid, foreign_sid = uuid4(), uuid4(), uuid4()
    fake_db = _FakeSession(one_map={})
    u = {"id": uid, "sid": cur_sid, "role": "user", "email": "a@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(security.revoke_session(foreign_sid, _fake_request(), u))
    assert exc.value.status_code == 404
    # Ensure no security event is logged when nothing was deleted
    assert not any("user_security_events" in sql for sql, _ in fake_db.executed)


def test_revoke_own_session_logs_security_event() -> None:
    uid, cur_sid, target_sid = uuid4(), uuid4(), uuid4()
    fake_db = _FakeSession(one_map={"DELETE FROM public.sessions": {"id": target_sid}})
    u = {"id": uid, "sid": cur_sid, "role": "user", "email": "a@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        res = asyncio.run(security.revoke_session(target_sid, _fake_request(), u))
    assert res == {"ok": True, "revoked_id": str(target_sid)}
    assert any("INSERT INTO public.user_security_events" in sql for sql, _ in fake_db.executed)


def test_revoke_all_sessions_keep_current_flag() -> None:
    uid, cur_sid = uuid4(), uuid4()
    fake_db = _FakeSession(
        rows_map={"DELETE FROM public.sessions": [{"id": uuid4()}, {"id": uuid4()}]}
    )
    u = {"id": uid, "sid": cur_sid, "role": "user", "email": "a@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        res = asyncio.run(
            security.revoke_all_sessions(
                _fake_request(), u, security.RevokeAllBody(keep_current=True)
            )
        )
    assert res == {"ok": True, "revoked_count": 2, "kept_current": True}
    delete_sql = fake_db.executed[0][0]
    assert "id <> :sid" in delete_sql
    assert any("INSERT INTO public.user_security_events" in sql for sql, _ in fake_db.executed)


# ---------------------------------------------------------------------------
# Security status & events
# ---------------------------------------------------------------------------


def test_security_status_is_honest_about_mfa() -> None:
    uid, cur_sid = uuid4(), uuid4()
    fake_db = _FakeSession(
        one_map={
            "FROM public.users": {
                "verified_at": datetime.now(UTC),
                "privacy_prefs": {"essential_only": True},
                "retention_days": 90,
            },
            "count(*)::int AS c": {"c": 3},
        }
    )
    u = {"id": uid, "sid": cur_sid, "role": "user", "email": "a@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        res = asyncio.run(security.security_status(u))
    assert res["mfa_enabled"] is False
    assert res["mfa_supported"] is False
    assert "managed" in res["mfa_guidance"].lower()
    assert res["email_verified"] is True
    assert res["active_sessions"] == 3
    assert res["retention_days"] == 90


# ---------------------------------------------------------------------------
# Data export & privacy update
# ---------------------------------------------------------------------------


def test_export_excludes_password_hash_and_tokens() -> None:
    uid, cur_sid = uuid4(), uuid4()
    fake_db = _FakeSession(
        one_map={
            "FROM public.users": {
                "id": uid,
                "email": "user@example.com",
                "name": "Test User",
                "role": "user",
                "password_hash": "$argon2id$leaked",
                "access_token": "tok-leak",
                "privacy_prefs": {"essential_only": True},
                "retention_days": 30,
            }
        },
        rows_map={
            "FROM public.documents": [
                {"id": uuid4(), "filename": "report.pdf", "secret": "should-strip"}
            ],
            "FROM public.user_security_events": [
                {"id": uuid4(), "event_type": "privacy.updated", "summary": "Updated"}
            ],
        },
    )
    u = {"id": uid, "sid": cur_sid, "role": "user", "email": "user@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        exported = asyncio.run(security.export_account_data(u))

    serialized = str(exported).lower()
    assert "password_hash" not in serialized
    assert "$argon2id$" not in serialized
    assert "access_token" not in serialized
    assert "refresh_token" not in serialized
    assert "should-strip" not in serialized
    assert exported["profile"]["email"] == "user@example.com"
    assert len(exported["documents"]) == 1
    assert len(exported["security_events"]) == 1


def test_update_privacy_requires_at_least_one_field() -> None:
    u = {"id": uuid4(), "sid": uuid4(), "role": "user", "email": "u@example.com"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            security.update_privacy_prefs(security.PrivacyUpdateBody(), _fake_request(), u)
        )
    assert exc.value.status_code == 422


def test_update_privacy_logs_event() -> None:
    uid = uuid4()
    fake_db = _FakeSession(
        one_map={
            "SELECT privacy_prefs, retention_days": {
                "privacy_prefs": {"essential_only": False},
                "retention_days": None,
            },
            "UPDATE public.users": {
                "privacy_prefs": {"essential_only": True},
                "retention_days": 180,
            },
        }
    )
    u = {"id": uid, "sid": uuid4(), "role": "user", "email": "u@example.com"}
    with patch.object(security, "db", _make_fake_db(fake_db)):
        res = asyncio.run(
            security.update_privacy_prefs(
                security.PrivacyUpdateBody(
                    privacy_prefs={"essential_only": True},
                    retention_days=180,
                ),
                _fake_request(),
                u,
            )
        )
    assert res["ok"] is True
    assert res["privacy_prefs"] == {"essential_only": True}
    assert res["retention_days"] == 180
    assert any("INSERT INTO public.user_security_events" in sql for sql, _ in fake_db.executed)


# ---------------------------------------------------------------------------
# Public /status & Admin /monitoring
# ---------------------------------------------------------------------------


def test_public_status_ok_and_degraded_without_leaking_secrets() -> None:
    ok_db = _FakeSession(one_map={"SELECT 1": {"ok": 1}})
    with patch.object(security, "db", _make_fake_db(ok_db)):
        res = asyncio.run(security.public_status())
    assert res["status"] == "ok"
    assert res["components"] == {"api": "operational", "database": "operational"}
    assert set(res.keys()) == {"status", "version", "components", "timestamp"}

    @asynccontextmanager
    async def _failing_db(uid=None):
        raise RuntimeError("postgresql://secret:pass@db.internal:5432/documind")
        yield  # pragma: no cover

    with patch.object(security, "db", _failing_db):
        degraded = asyncio.run(security.public_status())
    assert degraded["status"] == "degraded"
    assert degraded["components"] == {"api": "operational", "database": "degraded"}
    leaked = str(degraded).lower()
    assert "secret" not in leaked
    assert "postgresql://" not in leaked
    assert "db.internal" not in leaked
    assert "traceback" not in leaked


def test_admin_monitoring_rejects_non_admin() -> None:
    non_admin = {"id": uuid4(), "sid": uuid4(), "role": "user", "email": "u@example.com"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(security.admin_monitoring(non_admin))
    assert exc.value.status_code == 403


def test_admin_monitoring_returns_privacy_safe_metrics() -> None:
    admin = {"id": uuid4(), "sid": uuid4(), "role": "admin", "email": "admin@example.com"}
    fake_db = _FakeSession(
        one_map={"dm_management_report()": {
            "report": {
                "registrations": {"total": 5},
                "indexing": {"success": 3, "failed": 1, "in_progress": 2},
                "storage_bytes": 700,
                "latency_ms": {"p95": 1000},
                "features": {"messages": 1, "conversations": 2, "workspaces": 3, "support_tickets": 4},
            },
            "total": 0, "spend": 0, "sessions": 5, "failed_jobs": 1, "failed_docs": 1,
        }},
        rows_map={
            "FROM public.user_security_events": [
                {"event_type": "session.revoked", "count": 4},
                {"event_type": "privacy.updated", "count": 2},
            ]
        },
    )
    with patch.object(security, "db", _make_fake_db(fake_db)):
        res = asyncio.run(security.admin_monitoring(admin))
    assert res["status"] == "ok"
    assert res["counts"]["users"] == 5
    assert res["counts"]["documents"] == 6
    assert "failed_documents" in res["alerts"]
    assert res["account_scope"] == "current_administrator"
    assert len(fake_db.executed) == 2
    assert res["active_sessions"] == 5
    assert res["security_events_24h"]["total"] == 6
    assert "email" not in str(res).lower()


# ---------------------------------------------------------------------------
# Migration 022 AST & FORCE RLS check
# ---------------------------------------------------------------------------


def test_migration_022_structure_and_force_rls() -> None:
    source = MIGRATION_022.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MIGRATION_022))
    func_names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"upgrade", "downgrade"} <= func_names
    assert 'revision = "022"' in source
    assert 'down_revision = "021"' in source

    for snippet in (
        "user_agent text",
        "ip_hint text",
        "label text",
        "last_used_at timestamptz",
        "privacy_prefs jsonb NOT NULL DEFAULT '{}'::jsonb",
        "retention_days integer",
        "CREATE TABLE IF NOT EXISTS public.user_security_events",
        "ALTER TABLE public.user_security_events ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.user_security_events FORCE ROW LEVEL SECURITY",
        "REVOKE ALL ON public.user_security_events FROM PUBLIC",
        "public.dm_uid()",
    ):
        assert snippet in source, f"Missing expected migration snippet: {snippet}"

    assert "password_hash" not in source.split("def upgrade")[1].split("def downgrade")[0].replace(
        "NEVER grant password_hash", ""
    )
