"""Published plan enforcement, validation, caching, and impact preview helpers."""

from __future__ import annotations

import copy
import math
import time
from collections.abc import Callable
from typing import Any

PLAN_ORDER: tuple[str, ...] = ("Free", "Pro", "Business")
PLAN_CACHE_TTL_SECONDS: float = 60.0

DEFAULT_PLANS: dict[str, dict[str, Any]] = {
    "Free": {
        "price_inr_monthly": 0,
        "documents": 10,
        "pages_per_pdf": 100,
        "max_file_mb": 10,
        "workspaces": 1,
        "workspace_members": 3,
        "multi_format_import": False,
        "priority_indexing": False,
        "branding": False,
        "audit_exports": False,
    },
    "Pro": {
        "price_inr_monthly": 2499,
        "documents": 100,
        "pages_per_pdf": 300,
        "max_file_mb": 50,
        "workspaces": 10,
        "workspace_members": 20,
        "multi_format_import": True,
        "priority_indexing": True,
        "branding": False,
        "audit_exports": False,
    },
    "Business": {
        "price_inr_monthly": 20000,
        "documents": 1000,
        "pages_per_pdf": None,
        "max_file_mb": 100,
        "workspaces": 50,
        "workspace_members": 100,
        "multi_format_import": True,
        "priority_indexing": True,
        "branding": True,
        "audit_exports": True,
    },
}

_LIMIT_BOUNDS: dict[str, tuple[int, int]] = {
    "price_inr_monthly": (0, 1_000_000),
    "documents": (1, 100_000),
    "pages_per_pdf": (1, 10_000),
    "max_file_mb": (1, 1_024),
    "workspaces": (1, 1_000),
    "workspace_members": (1, 10_000),
}

_BOOL_FLAGS: tuple[str, ...] = (
    "multi_format_import",
    "priority_indexing",
    "branding",
    "audit_exports",
)

_ORDERED_FIELDS: tuple[str, ...] = (
    "price_inr_monthly",
    "documents",
    "pages_per_pdf",
    "max_file_mb",
    "workspaces",
    "workspace_members",
)

_PLAN_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def normalize_plan_config(plan: str, config: dict[str, Any] | None) -> dict[str, Any]:
    """Merge a partial or legacy-keyed config with DEFAULT_PLANS[plan]."""
    base = copy.deepcopy(DEFAULT_PLANS[plan])
    if not isinstance(config, dict):
        return base

    raw = dict(config)
    if "price_inr_monthly" not in raw and "price" in raw:
        raw["price_inr_monthly"] = raw["price"]
    if "pages_per_pdf" not in raw and "pages" in raw:
        raw["pages_per_pdf"] = raw["pages"]

    if "features" in raw and isinstance(raw["features"], list):
        feature_set = set(raw["features"])
        for flag in _BOOL_FLAGS:
            if flag not in raw:
                raw[flag] = flag in feature_set

    for key in _LIMIT_BOUNDS:
        if key in raw:
            base[key] = raw[key]
    for flag in _BOOL_FLAGS:
        if flag in raw:
            base[flag] = raw[flag]
    return base


def _validate_single_config(plan: str, config: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if plan not in DEFAULT_PLANS:
        return [f"Unknown plan: {plan!r}. Expected one of {', '.join(PLAN_ORDER)}."]
    if not isinstance(config, dict):
        return ["Plan configuration must be a JSON object."]

    # Validate any explicitly supplied numeric limits
    for field, (low, high) in _LIMIT_BOUNDS.items():
        if field not in config:
            continue
        val = config[field]
        if field == "pages_per_pdf" and val is None:
            continue
        if not _is_strict_int(val):
            errors.append(f"{plan}.{field} must be an integer.")
            continue
        if val < low or val > high:
            errors.append(f"{plan}.{field} must be between {low} and {high}.")

    price = config.get("price_inr_monthly")
    if price is not None and _is_strict_int(price):
        if plan == "Free" and price != 0:
            errors.append("Free.price_inr_monthly must be 0.")
        elif plan in ("Pro", "Business") and price <= 0:
            errors.append(f"{plan}.price_inr_monthly must be greater than 0.")

    for flag in _BOOL_FLAGS:
        if flag in config and not isinstance(config[flag], bool):
            errors.append(f"{plan}.{flag} must be a boolean.")

    return errors


def _comparable(val: Any) -> float:
    if val is None:
        return math.inf
    return float(val)


def validate_plan_draft(
    plan: str,
    config: dict[str, Any],
    all_configs: dict[str, dict[str, Any]] | None = None,
    *,
    raise_on_error: bool = False,
) -> list[str]:
    """Validate a plan draft and optionally enforce Free <= Pro <= Business ordering.

    Returns a list of human-readable error strings. When ``raise_on_error=True``
    and validation fails, raises ``ValueError``.
    """
    errors: list[str] = _validate_single_config(plan, config)
    if plan not in DEFAULT_PLANS or not isinstance(config, dict):
        if errors and raise_on_error:
            raise ValueError("; ".join(errors))
        return errors

    normalized_self = normalize_plan_config(plan, config)
    if not errors:
        errors.extend(_validate_single_config(plan, normalized_self))

    if all_configs is not None and not errors:
        merged: dict[str, dict[str, Any]] = {}
        for tier in PLAN_ORDER:
            if tier == plan:
                merged[tier] = normalized_self
            else:
                merged[tier] = normalize_plan_config(
                    tier, all_configs.get(tier, DEFAULT_PLANS[tier])
                )

        for field in _ORDERED_FIELDS:
            free_val = merged["Free"].get(field)
            pro_val = merged["Pro"].get(field)
            biz_val = merged["Business"].get(field)
            if not (
                _comparable(free_val) <= _comparable(pro_val) <= _comparable(biz_val)
            ):
                errors.append(
                    f"Ordering violation for {field}: Free ({free_val}) <= Pro ({pro_val}) <= Business ({biz_val}) required."
                )

    if errors and raise_on_error:
        raise ValueError("; ".join(errors))
    return errors


def invalidate_plan_cache(plan: str | None = None) -> None:
    """Invalidate cached published plan limits (one plan or all plans)."""
    if plan is None:
        _PLAN_CACHE.clear()
    else:
        _PLAN_CACHE.pop(plan, None)


def get_published_plan_limits(
    plan: str,
    loader: Callable[[str], dict[str, Any] | None] | None = None,
    *,
    ttl_seconds: float = PLAN_CACHE_TTL_SECONDS,
) -> dict[str, Any]:
    """Return published limits for ``plan`` with TTL cache and safe fallback.

    Falls back to ``DEFAULT_PLANS[plan]`` if ``loader`` is omitted, returns
    ``None``, raises an exception, or returns an invalid configuration.
    """
    if plan not in DEFAULT_PLANS:
        raise ValueError(f"Unknown plan: {plan!r}")

    now = time.monotonic()
    cached = _PLAN_CACHE.get(plan)
    if cached is not None:
        expires_at, data = cached
        if now < expires_at:
            return copy.deepcopy(data)

    resolved: dict[str, Any] | None = None
    if loader is not None:
        try:
            loaded = loader(plan)
            if isinstance(loaded, dict):
                candidate = normalize_plan_config(plan, loaded)
                if not validate_plan_draft(plan, candidate):
                    resolved = candidate
        except Exception:  # noqa: BLE001 - safe fallback to defaults
            resolved = None

    if resolved is None:
        resolved = copy.deepcopy(DEFAULT_PLANS[plan])

    _PLAN_CACHE[plan] = (now + max(0.0, ttl_seconds), copy.deepcopy(resolved))
    return copy.deepcopy(resolved)


def _extract_numeric(row: dict[str, Any], *keys: str) -> int:
    for key in keys:
        val = row.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return int(val)
    return 0


def compute_impact_preview(
    plan: str,
    proposed: dict[str, Any],
    user_usage_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute how many users on ``plan`` would exceed ``proposed`` limits."""
    normalized = normalize_plan_config(plan, proposed)
    doc_limit = normalized.get("documents")
    page_limit = normalized.get("pages_per_pdf")
    size_limit = normalized.get("max_file_mb")

    scoped_rows = [
        r
        for r in user_usage_rows
        if "plan" not in r or r.get("plan") is None or r.get("plan") == plan
    ]

    exceeding_count = 0
    docs_exceeding = 0
    pages_exceeding = 0
    size_exceeding = 0

    for row in scoped_rows:
        docs_used = _extract_numeric(row, "documents", "documents_used", "docs_this_month")
        max_pages = _extract_numeric(row, "pages_per_pdf", "max_pages", "max_pdf_pages")
        max_size = _extract_numeric(row, "max_file_mb", "max_upload_mb")

        hit_doc = doc_limit is not None and docs_used > doc_limit
        hit_page = page_limit is not None and max_pages > page_limit
        hit_size = size_limit is not None and max_size > size_limit

        if hit_doc:
            docs_exceeding += 1
        if hit_page:
            pages_exceeding += 1
        if hit_size:
            size_exceeding += 1
        if hit_doc or hit_page or hit_size:
            exceeding_count += 1

    return {
        "plan": plan,
        "users_on_plan": len(scoped_rows),
        "exceeding_count": exceeding_count,
        "breakdown": {
            "documents": docs_exceeding,
            "pages_per_pdf": pages_exceeding,
            "max_file_mb": size_exceeding,
        },
    }
