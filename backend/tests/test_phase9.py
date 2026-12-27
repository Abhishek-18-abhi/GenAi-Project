"""Offline unit tests for Phase 9 collaboration, admin platform APIs, migration 021, and routes."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from app.api.v1 import collaboration
from app.main import app
from fastapi import HTTPException
from pydantic import ValidationError

MIGRATION_021 = (
    Path(__file__).parents[1]
    / "alembic"
    / "versions"
    / "021_phase9_business_admin.py"
)


def _fake_request() -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(request_id="req-phase9-test"))


# ---------------------------------------------------------------------------
# Role boundary & security invariant tests
# ---------------------------------------------------------------------------


def test_workspace_admin_is_not_platform_admin() -> None:
    # A user whose platform role is "user" (even if they are a workspace "admin")
    ws_admin_user = {"id": uuid4(), "email": "wsadmin@example.com", "role": "user", "name": "WS"}
    with pytest.raises(HTTPException) as exc:
        collaboration._require_platform_admin(ws_admin_user)
    assert exc.value.status_code == 403

    # Verify async endpoints enforce this strictly before touching DB
    with pytest.raises(HTTPException) as exc2:
        asyncio.run(collaboration.admin_analytics(ws_admin_user))
    assert exc2.value.status_code == 403

    with pytest.raises(HTTPException) as exc3:
        asyncio.run(collaboration.admin_subscription_matrix(ws_admin_user))
    assert exc3.value.status_code == 403

    with pytest.raises(HTTPException) as exc4:
        asyncio.run(
            collaboration.admin_set_user_status(
                uuid4(),
                collaboration.UserStatusPatch(suspended=True, reason="test"),
                _fake_request(),
                ws_admin_user,
            )
        )
    assert exc4.value.status_code == 403

    with pytest.raises(HTTPException) as exc5:
        asyncio.run(
            collaboration.admin_patch_platform_settings(
                collaboration.PlatformSettingsPatch(maintenance_mode=True),
                _fake_request(),
                ws_admin_user,
            )
        )
    assert exc5.value.status_code == 403


def test_admin_cannot_suspend_self() -> None:
    admin_id = uuid4()
    admin_user = {"id": admin_id, "email": "admin@example.com", "role": "admin", "name": "Admin"}
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            collaboration.admin_set_user_status(
                admin_id,
                collaboration.UserStatusPatch(suspended=True, reason="oops"),
                _fake_request(),
                admin_user,
            )
        )
    assert exc.value.status_code == 400
    assert "own account" in str(exc.value.detail).lower()


# ---------------------------------------------------------------------------
# Input validation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("color,expected", [("#1a2b3c", "#1A2B3C"), ("#FFFFFF", "#FFFFFF"), (None, None)])
def test_workspace_brand_color_accepts_valid_hex(color: str | None, expected: str | None) -> None:
    patch_body = collaboration.WorkspaceSettingsPatch(brand_color=color)
    assert patch_body.brand_color == expected


@pytest.mark.parametrize("bad_color", ["red", "#12345", "#1234567", "123456", "#GGGGGG", ""])
def test_workspace_brand_color_rejects_invalid_hex(bad_color: str) -> None:
    with pytest.raises(ValidationError):
        collaboration.WorkspaceSettingsPatch(brand_color=bad_color)


def test_transfer_confirmation_guard() -> None:
    target = uuid4()
    ok = collaboration.WorkspaceTransferBody(new_owner_id=target, confirm="TRANSFER")
    assert ok.confirm == "TRANSFER"

    for bad in ("transfer", "YES", "", "MOVE"):
        with pytest.raises(ValidationError):
            collaboration.WorkspaceTransferBody(new_owner_id=target, confirm=bad)  # type: ignore[arg-type]


def test_member_role_and_approval_status_validation() -> None:
    for role in ("admin", "editor", "viewer"):
        assert collaboration.MemberRolePatch(role=role).role == role
    with pytest.raises(ValidationError):
        collaboration.MemberRolePatch(role="owner")  # type: ignore[arg-type]

    for status in ("pending", "approved", "rejected"):
        assert collaboration.DocumentApprovalPatch(status=status).status == status
    with pytest.raises(ValidationError):
        collaboration.DocumentApprovalPatch(status="deleted")  # type: ignore[arg-type]


def test_ticket_status_validation() -> None:
    for status in ("open", "in_progress", "awaiting_user", "resolved", "closed"):
        body = collaboration.TicketAdminPatch(status=status, admin_note="noted")
        assert body.status == status
    with pytest.raises(ValidationError):
        collaboration.TicketAdminPatch(status="unknown")  # type: ignore[arg-type]


def test_platform_settings_upload_mb_bounds() -> None:
    assert collaboration.PlatformSettingsPatch(max_upload_mb_override=1).max_upload_mb_override == 1
    assert collaboration.PlatformSettingsPatch(max_upload_mb_override=100).max_upload_mb_override == 100
    assert collaboration.PlatformSettingsPatch(max_upload_mb_override=None).max_upload_mb_override is None

    for bad in (0, -5, 101, 500):
        with pytest.raises(ValidationError):
            collaboration.PlatformSettingsPatch(max_upload_mb_override=bad)


def test_temp_pro_days_bounds() -> None:
    assert collaboration.TempProPatch(days=1).days == 1
    assert collaboration.TempProPatch(days=365).days == 365
    for bad in (0, -1, 366):
        with pytest.raises(ValidationError):
            collaboration.TempProPatch(days=bad)


# ---------------------------------------------------------------------------
# Subscription matrix proposal invariant
# ---------------------------------------------------------------------------


def test_subscription_matrix_is_proposal_only() -> None:
    admin_user = {"id": uuid4(), "email": "admin@example.com", "role": "admin", "name": "Admin"}
    matrix = asyncio.run(collaboration.admin_subscription_matrix(admin_user))
    assert matrix["status"] == "proposal_only"
    assert matrix["enforced"] is False
    tier_names = {t["tier"] for t in matrix["tiers"]}
    assert tier_names == {"free", "pro", "business"}


# ---------------------------------------------------------------------------
# Migration 021 AST & FORCE RLS check
# ---------------------------------------------------------------------------


def test_migration_021_structure_rls_and_grants() -> None:
    source = MIGRATION_021.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(MIGRATION_021))
    func_names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"upgrade", "downgrade"} <= func_names
    assert 'revision = "021"' in source
    assert 'down_revision = "020"' in source

    # Column additions
    for col in (
        "department text",
        "brand_color text",
        "brand_name text",
        "expires_at timestamptz",
        "approval_status text",
        "suspended boolean NOT NULL DEFAULT false",
        "pro_expires_at timestamptz",
        "last_active_at timestamptz",
    ):
        assert col in source, f"Missing column definition: {col}"

    # All 4 new tables have ENABLE + FORCE RLS and REVOKE FROM PUBLIC
    for table in (
        "public.workspace_comments",
        "public.workspace_activity",
        "public.support_tickets",
        "public.platform_settings",
    ):
        assert f"CREATE TABLE {table}" in source
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in source
        assert f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" in source
        assert f"REVOKE ALL ON {table} FROM PUBLIC" in source
        assert f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY" in source
        assert f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY" in source
        assert f"DROP TABLE IF EXISTS {table}" in source

    # NEVER grant password_hash (only mention it in a comment, never in GRANT)
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if "GRANT " in stripped.upper():
            assert "password_hash" not in stripped.lower(), f"Forbidden grant on password_hash: {line}"

    # Conditional least-privilege role grants
    assert "documind_app" in source and "documind_web" in source


# ---------------------------------------------------------------------------
# OpenAPI route registration check
# ---------------------------------------------------------------------------


def test_phase9_routes_registered() -> None:
    schema = app.openapi()
    routes = {
        (method.upper(), path)
        for path, ops in schema["paths"].items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    expected = {
        ("PATCH", "/api/v1/workspaces/{wid}/settings"),
        ("PATCH", "/api/v1/workspaces/{wid}/members/{member_id}/role"),
        ("PATCH", "/api/v1/workspaces/{wid}/documents/{did}/approval"),
        ("POST", "/api/v1/workspaces/{wid}/transfer"),
        ("GET", "/api/v1/workspaces/{wid}/comments"),
        ("POST", "/api/v1/workspaces/{wid}/comments"),
        ("DELETE", "/api/v1/workspaces/{wid}/comments/{cid}"),
        ("GET", "/api/v1/workspaces/{wid}/activity"),
        ("GET", "/api/v1/admin/analytics"),
        ("PATCH", "/api/v1/admin/users/{uid}/status"),
        ("PATCH", "/api/v1/admin/users/{uid}/pro-temp"),
        ("GET", "/api/v1/tickets"),
        ("POST", "/api/v1/tickets"),
        ("GET", "/api/v1/admin/tickets"),
        ("PATCH", "/api/v1/admin/tickets/{tid}"),
        ("GET", "/api/v1/platform/banner"),
        ("GET", "/api/v1/admin/platform/settings"),
        ("PATCH", "/api/v1/admin/platform/settings"),
        ("GET", "/api/v1/admin/subscription-matrix"),
    }
    missing = expected - routes
    assert not missing, f"Missing Phase 9 routes: {sorted(missing)}"


def test_platform_banner_safe_default() -> None:
    user = {"id": uuid4(), "email": "u@example.com", "role": "user", "name": "User"}

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def rows(self, sql, **params):
            return []

    with patch.object(collaboration, "db", return_value=FakeSession()):
        result = asyncio.run(collaboration.platform_banner(user))
    assert result == {"maintenance_mode": False, "announcement": ""}
