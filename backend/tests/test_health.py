import asyncio
import logging
from unittest.mock import AsyncMock

import httpx
import pytest
from app.api.v1 import admin
from app.core import health
from app.main import app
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


@pytest.mark.parametrize(
    "privileges",
    [
        {"superuser": True},
        {"bypassrls": True},
        {"owned_tenant_tables": ["documents"]},
    ],
)
def test_production_rejects_unsafe_role_without_lifespan_and_recovers(monkeypatch, privileges):
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(health, "_role_verified", False)
    safe = {
        "role": "runtime",
        "superuser": False,
        "bypassrls": False,
        "owned_tenant_tables": [],
    }
    check = AsyncMock(side_effect=[safe | privileges, safe.copy()])
    monkeypatch.setattr(health, "runtime_role_check", check)
    monkeypatch.setattr("app.main.by_ip", AsyncMock())

    async def requests():
        # ASGITransport does not run the application lifespan.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            rejected = await client.get("/health")
            assert rejected.status_code == 503
            assert rejected.json() == {"status": "unavailable"}
            assert rejected.headers["cache-control"] == "private, no-store"
            assert (await client.get("/health")).status_code == 200
            assert (await client.get("/health")).status_code == 200

    asyncio.run(requests())
    assert check.await_count == 2


def test_local_unsafe_role_warns_without_blocking(monkeypatch, caplog):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.setattr(health, "_role_verified", False)
    monkeypatch.setattr(
        health,
        "runtime_role_check",
        AsyncMock(
            return_value={
                "role": "local",
                "superuser": True,
                "bypassrls": False,
                "owned_tenant_tables": ["documents"],
            }
        ),
    )
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        result = asyncio.run(health.check_runtime_role())
    assert result["check_available"]
    assert "superuser" in caplog.text and "owns tenant tables" in caplog.text
    assert asyncio.run(health.runtime_ready())
