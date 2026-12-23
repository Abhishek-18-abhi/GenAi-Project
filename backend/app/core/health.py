"""Operational database checks kept off the public health response."""

import logging

from .database import db

logger = logging.getLogger("uvicorn.error")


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


def warn_if_unsafe_role(result: dict) -> None:
    """Warn only when the live role can bypass tenant row security."""
    reasons = []
    if result.get("superuser"):
        reasons.append("superuser")
    if result.get("bypassrls"):
        reasons.append("BYPASSRLS")
    if result.get("owned_tenant_tables"):
        reasons.append("owns tenant tables")
    if reasons:
        logger.warning("Database runtime role has unsafe privileges: %s", ", ".join(reasons))


async def check_runtime_role() -> dict:
    try:
        result = await runtime_role_check()
    except Exception:
        # Avoid logging driver exceptions, which can contain connection details.
        return {"check_available": False}
    result["check_available"] = True
    warn_if_unsafe_role(result)
    return result
