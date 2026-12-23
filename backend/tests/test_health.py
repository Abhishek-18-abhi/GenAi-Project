import asyncio
import logging
from unittest.mock import AsyncMock

from app.api.v1 import admin
from app.core import health
from app.main import health as public_health


def test_public_health_is_minimal():
    assert asyncio.run(public_health()) == {"status": "ok"}


def test_admin_health_includes_runtime_check(monkeypatch):
    result = {"role": "documind_runtime", "superuser": False}
    monkeypatch.setattr(admin, "check_runtime_role", AsyncMock(return_value=result))
    response = asyncio.run(admin.health({"role": "admin"}))
    assert response == {"status": "ok", "runtime_role": result}


def test_admin_health_requires_admin():
    from fastapi import HTTPException

    try:
        asyncio.run(admin.health({"role": "user"}))
    except HTTPException as error:
        assert error.status_code == 403
    else:
        raise AssertionError("non-admin access was allowed")


def test_runtime_role_warning_only_for_unsafe_privileges(caplog):
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        health.warn_if_unsafe_role(
            {"superuser": False, "bypassrls": False, "owned_tenant_tables": []}
        )
        assert not caplog.records
        health.warn_if_unsafe_role(
            {"superuser": False, "bypassrls": True, "owned_tenant_tables": []}
        )
    assert len(caplog.records) == 1
    assert "BYPASSRLS" in caplog.text
