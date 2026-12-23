"""Operational database checks kept off the public health response."""

import asyncio
import logging
import os

from .database import db

logger = logging.getLogger("uvicorn.error")
_role_lock = asyncio.Lock()
_role_verified = False


def production() -> bool:
    return bool(os.getenv("VERCEL")) or os.getenv("VERCEL_ENV") == "production"


async def runtime_role_check() -> dict:
    """Report RLS-sensitive properties of the configured database role."""
    async with db() as session:
        return await session.one(
            """SELECT r.rolname AS role, r.rolsuper AS superuser,
            r.rolbypassrls AS bypassrls,
            coalesce(array_agg(c.relname ORDER BY c.relname)
                FILTER (WHERE c.relname IS NOT NULL AND n.oid IS NOT NULL),
                ARRAY[]::name[]) AS owned_tenant_tables
            FROM pg_roles r
            LEFT JOIN pg_class c ON c.relowner = r.oid AND c.relrowsecurity
            LEFT JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
            WHERE r.rolname = current_user
            GROUP BY r.rolname, r.rolsuper, r.rolbypassrls"""
        )


def _unsafe_privileges(result: dict) -> list[str]:
    reasons = []
    if result.get("superuser"):
        reasons.append("superuser")
    if result.get("bypassrls"):
        reasons.append("BYPASSRLS")
    if result.get("owned_tenant_tables"):
        reasons.append("owns tenant tables")
    return reasons


def warn_if_unsafe_role(result: dict) -> None:
    reasons = _unsafe_privileges(result)
    if reasons:
        logger.warning(
            "Database runtime role has unsafe privileges: %s", ", ".join(reasons)
        )


def role_ready(result: dict) -> bool:
    return bool(result.get("check_available")) and not _unsafe_privileges(result)


async def check_runtime_role() -> dict:
    global _role_verified
    try:
        result = await runtime_role_check()
    except Exception:
        # Avoid logging driver exceptions, which can contain connection details.
        result = {}
    result["check_available"] = {
        "superuser",
        "bypassrls",
        "owned_tenant_tables",
    } <= result.keys()
    if result["check_available"]:
        warn_if_unsafe_role(result)
    else:
        logger.warning("Database runtime role check unavailable")
    # An unsuccessful admin recheck must invalidate a previous successful check.
    _role_verified = production() and role_ready(result)
    return result


async def runtime_ready() -> bool:
    """Check before serving even when a serverless host skips ASGI startup."""
    if not production() or _role_verified:
        return True
    async with _role_lock:
        return _role_verified or role_ready(await check_runtime_role())
