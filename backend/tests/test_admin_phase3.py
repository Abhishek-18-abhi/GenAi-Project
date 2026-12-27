"""Phase 3 backend tests: plan drafts, impact preview, publish, rollback, cache, subscriptions overview, RBAC, migration 032."""

from __future__ import annotations

import ast
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/documind")
os.environ.setdefault("JWT_SECRET", "t" * 40)

from app import main as app_main
from app.api.v1 import admin_plans_v2
from app.core.security import user as get_current_user
from app.main import app
from app.services import plan_enforcement

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "032_plan_versions.py"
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
        return None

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
def _reset_state(monkeypatch):
    async def _ready():
        return True

    async def _noop_ip(_request):
        return None

    monkeypatch.setattr(app_main, "runtime_ready", _ready)
    monkeypatch.setattr(app_main, "by_ip", _noop_ip)
    app.dependency_overrides.clear()
    plan_enforcement.invalidate_plan_cache()
    yield
    app.dependency_overrides.clear()
    plan_enforcement.invalidate_plan_cache()


# ---------------------------------------------------------------------------
# Defaults, Validation, Cache & Impact Preview tests
# ---------------------------------------------------------------------------


def test_default_plans_match_exact_specs():
    free = plan_enforcement.DEFAULT_PLANS["Free"]
    pro = plan_enforcement.DEFAULT_PLANS["Pro"]
    biz = plan_enforcement.DEFAULT_PLANS["Business"]

    assert (free["price_inr_monthly"], free["documents"], free["pages_per_pdf"], free["max_file_mb"]) == (
        0,
        10,
        100,
        10,
    )
    assert (pro["price_inr_monthly"], pro["documents"], pro["pages_per_pdf"], pro["max_file_mb"]) == (
        2499,
        100,
        300,
        50,
    )
    assert (biz["price_inr_monthly"], biz["documents"], biz["pages_per_pdf"]) == (
        20000,
        1000,
        None,
    )


def test_validate_plan_draft_ordering_and_bounds():
    # Valid config with default ordering
    assert (
        plan_enforcement.validate_plan_draft(
            "Pro",
            {"documents": 150, "pages_per_pdf": 350, "price_inr_monthly": 2999},
            all_configs=plan_enforcement.DEFAULT_PLANS,
        )
        == []
    )

    # Ordering violation: Free > Pro
    errs = plan_enforcement.validate_plan_draft(
        "Free",
        {"documents": 200},
        all_configs=plan_enforcement.DEFAULT_PLANS,
    )
    assert any("Ordering violation" in e and "documents" in e for e in errs)

    # Ordering violation: Pro > Business
    errs = plan_enforcement.validate_plan_draft(
        "Pro",
        {"documents": 5000},
        all_configs=plan_enforcement.DEFAULT_PLANS,
    )
    assert any("Ordering violation" in e and "documents" in e for e in errs)

    # Negative / zero / huge max
    errs_neg = plan_enforcement.validate_plan_draft("Free", {"documents": 0, "max_file_mb": -5})
    assert len(errs_neg) >= 2

    errs_huge = plan_enforcement.validate_plan_draft("Pro", {"documents": 1_000_000, "max_file_mb": 99999})
    assert len(errs_huge) >= 2

    # Bool disguised as int rejected
    errs_bool = plan_enforcement.validate_plan_draft("Free", {"documents": True})
    assert errs_bool

    # Free must have price 0, Pro must have positive price
    assert plan_enforcement.validate_plan_draft("Free", {"price_inr_monthly": 100})
    assert plan_enforcement.validate_plan_draft("Pro", {"price_inr_monthly": 0})

    # raise_on_error raises ValueError
    with pytest.raises(ValueError):
        plan_enforcement.validate_plan_draft("Free", {"documents": -1}, raise_on_error=True)


def test_plan_cache_and_fallback_on_db_failure():
    calls = {"count": 0}

    def _loader(plan: str):
        calls["count"] += 1
        return {"documents": 25, "pages_per_pdf": 120, "max_file_mb": 15, "price_inr_monthly": 0}

    first = plan_enforcement.get_published_plan_limits("Free", loader=_loader, ttl_seconds=60)
    second = plan_enforcement.get_published_plan_limits("Free", loader=_loader, ttl_seconds=60)
    assert first["documents"] == 25
    assert second["documents"] == 25
    assert calls["count"] == 1

    # Mutating returned dict must not poison cache
    first["documents"] = 999
    assert plan_enforcement.get_published_plan_limits("Free", loader=_loader)["documents"] == 25

    plan_enforcement.invalidate_plan_cache("Free")

    def _failing_loader(_plan: str):
        raise RuntimeError("DB down")

    fallback = plan_enforcement.get_published_plan_limits("Free", loader=_failing_loader)
    assert fallback == plan_enforcement.DEFAULT_PLANS["Free"]


def test_compute_impact_preview_breakdown():
    rows = [
        {"plan": "Pro", "documents": 50, "pages_per_pdf": 200, "max_file_mb": 20},
        {"plan": "Pro", "documents": 120, "pages_per_pdf": 100, "max_file_mb": 20},  # hits docs
        {"plan": "Pro", "documents": 10, "pages_per_pdf": 350, "max_file_mb": 20},   # hits pages
        {"plan": "Pro", "documents": 150, "pages_per_pdf": 400, "max_file_mb": 60},  # hits all 3
        {"plan": "Free", "documents": 999, "pages_per_pdf": 999, "max_file_mb": 999},  # ignored
    ]
    preview = plan_enforcement.compute_impact_preview(
        "Pro",
        {"documents": 100, "pages_per_pdf": 300, "max_file_mb": 50},
        rows,
    )
    assert preview == {
        "plan": "Pro",
        "users_on_plan": 4,
        "exceeding_count": 3,
        "breakdown": {
            "documents": 2,
            "pages_per_pdf": 2,
            "max_file_mb": 1,
        },
    }


# ---------------------------------------------------------------------------
# Draft -> Preview -> Publish -> Rollback workflow tests
# ---------------------------------------------------------------------------


def test_draft_preview_publish_rollback_flow():
    now = datetime.now(UTC)
    admin = _make_user("admin", "admin")
    owner = _make_user("admin", "owner")

    # 1. GET published plans (viewer+)
    sess = _FakeSession(rows_results=[[], []])
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(_make_user("admin", "viewer")).get("/api/v1/admin/plans/published")
    assert r.status_code == 200
    body = r.json()
    assert body["enforced"] is True
    assert [i["plan"] for i in body["items"]] == ["Free", "Pro", "Business"]
    assert all(i["version"] == 0 for i in body["items"])

    # 2. PUT draft (admin+)
    sess = _FakeSession(rows_results=[[], [], []])
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(admin).put(
            "/api/v1/admin/plans/Pro/draft",
            json={"config": {"documents": 150, "pages_per_pdf": 350}, "reason": "bump pro"},
        )
    assert r.status_code == 200
    assert r.json()["draft"]["documents"] == 150
    assert any("plan_drafts" in q for q, _ in sess.queries)
    assert any("audit_logs" in q for q, _ in sess.queries)

    # 3. POST preview (admin+)
    sess = _FakeSession(
        one_results=[{"proposal": {"documents": 100, "pages_per_pdf": 300, "max_file_mb": 50}}],
        rows_results=[
            [
                {"user_id": str(uuid4()), "plan": "Pro", "documents": 130, "pages_per_pdf": 100},
                {"user_id": str(uuid4()), "plan": "Pro", "documents": 20, "pages_per_pdf": 50},
            ]
        ],
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(admin).post("/api/v1/admin/plans/Pro/preview", json={})
    assert r.status_code == 200
    assert r.json()["users_on_plan"] == 2
    assert r.json()["exceeding_count"] == 1

    # 4. POST publish rejects wrong confirm (400)
    r = _client_as(owner).post(
        "/api/v1/admin/plans/Pro/publish",
        json={"confirm": "publish pro"},
    )
    assert r.status_code == 400

    # 5. POST publish requires step-up (403)
    sess = _FakeSession(one_results=[{"admin_step_up_at": None}])
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(owner).post(
            "/api/v1/admin/plans/Pro/publish",
            json={"confirm": "PUBLISH PRO"},
        )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "step_up_required"

    # 6. POST publish succeeds (owner + fresh step-up + typed confirm)
    sess = _FakeSession(
        one_results=[
            {"admin_step_up_at": now},
            {"proposal": {"documents": 150, "pages_per_pdf": 350, "max_file_mb": 50, "price_inr_monthly": 2499}},
        ],
        rows_results=[
            [],  # latest published
            [],  # insert plan_versions
            [],  # delete draft
            [],  # audit_logs
        ],
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(owner).post(
            "/api/v1/admin/plans/Pro/publish",
            json={"confirm": "PUBLISH PRO", "reason": "Q1 rollout"},
        )
    assert r.status_code == 200
    assert r.json()["version"] == 1
    assert r.json()["config"]["documents"] == 150
    assert any("plan_versions" in q for q, _ in sess.queries)
    assert any("DELETE FROM public.plan_drafts" in q for q, _ in sess.queries)

    # 7. GET history (viewer+)
    sess = _FakeSession(
        rows_results=[
            [
                {
                    "id": uuid4(),
                    "plan": "Pro",
                    "version": 1,
                    "config": {"documents": 150},
                    "published_by": owner["id"],
                    "reason": "Q1 rollout",
                    "created_at": now,
                }
            ]
        ]
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(_make_user("admin", "viewer")).get("/api/v1/admin/plans/Pro/history")
    assert r.status_code == 200
    assert r.json()["items"][0]["version"] == 1

    # 8. POST rollback creates NEW version (owner + step-up)
    sess = _FakeSession(
        one_results=[
            {"admin_step_up_at": now},
            {"version": 1, "config": {"documents": 100, "pages_per_pdf": 300, "max_file_mb": 50, "price_inr_monthly": 2499}},
        ],
        rows_results=[
            [{"plan": "Pro", "version": 2, "config": {"documents": 150, "pages_per_pdf": 350, "max_file_mb": 50, "price_inr_monthly": 2499}}],
            [],  # insert v3
            [],  # audit_logs
        ],
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(owner).post(
            "/api/v1/admin/plans/Pro/rollback/1",
            json={"reason": "revert"},
        )
    assert r.status_code == 200
    assert r.json()["version"] == 3
    assert r.json()["restored_from"] == 1
    assert r.json()["config"]["documents"] == 100


# ---------------------------------------------------------------------------
# Subscriptions Overview, Extend & Revoke tests
# ---------------------------------------------------------------------------


def test_subscriptions_overview_no_fake_mrr(monkeypatch):
    monkeypatch.setattr(admin_plans_v2.settings, "billing_enabled", False)
    now = datetime.now(UTC)
    soon = now + timedelta(days=5)
    later = now + timedelta(days=60)

    sess = _FakeSession(
        one_results=[{"free_count": 12, "pro_count": 3, "business_count": 1}],
        rows_results=[
            [
                {
                    "user_id": uuid4(),
                    "email": "expiring@example.com",
                    "plan": "Pro",
                    "complimentary": True,
                    "status": "active",
                    "started": now - timedelta(days=25),
                    "expires": soon,
                },
                {
                    "user_id": uuid4(),
                    "email": "later@example.com",
                    "plan": "Business",
                    "complimentary": True,
                    "status": "active",
                    "started": now - timedelta(days=10),
                    "expires": later,
                },
            ]
        ],
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(_make_user("admin", "viewer")).get("/api/v1/admin/subscriptions/overview")
    assert r.status_code == 200
    data = r.json()
    assert data["billing_status"] == "Billing not enabled"
    assert data["billing_enabled"] is False
    assert "mrr" not in data and "revenue" not in data
    assert data["counts_by_plan"] == {"Free": 12, "Pro": 3, "Business": 1}
    assert len(data["grants"]) == 2
    assert len(data["expiring_in_14_days"]) == 1
    assert data["expiring_in_14_days"][0]["email"] == "e***@example.com"


def test_extend_and_revoke_subscription_require_step_up_and_audit():
    now = datetime.now(UTC)
    admin = _make_user("admin", "admin")
    target = uuid4()

    # Extend succeeds with step-up
    sess = _FakeSession(
        one_results=[{"admin_step_up_at": now}, {"status": "ok"}],
        rows_results=[[]],
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(admin).post(
            f"/api/v1/admin/subscriptions/{target}/extend",
            json={"days": 30, "expected": "Pro", "reason": "loyalty"},
        )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert any("audit_logs" in q for q, _ in sess.queries)

    # Revoke succeeds with step-up
    sess = _FakeSession(
        one_results=[{"admin_step_up_at": now}, {"status": "ok"}],
        rows_results=[[]],
    )
    with patch.object(admin_plans_v2, "db", _fake_db_factory(sess)):
        r = _client_as(admin).post(
            f"/api/v1/admin/subscriptions/{target}/revoke",
            json={"expected": "Pro", "reason": "trial ended"},
        )
    assert r.status_code == 200
    assert r.json()["plan"] == "Free"
    assert any("audit_logs" in q for q, _ in sess.queries)


# ---------------------------------------------------------------------------
# RBAC Matrix tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "method,path,payload,min_role",
    [
        ("GET", "/api/v1/admin/plans/published", None, "viewer"),
        ("GET", "/api/v1/admin/plans/Pro/history", None, "viewer"),
        ("GET", "/api/v1/admin/subscriptions/overview", None, "viewer"),
        ("PUT", "/api/v1/admin/plans/Pro/draft", {"config": {"documents": 120}}, "admin"),
        ("POST", "/api/v1/admin/plans/Pro/preview", {"config": {"documents": 120}}, "admin"),
        ("POST", "/api/v1/admin/plans/Pro/publish", {"confirm": "PUBLISH PRO"}, "owner"),
        ("POST", "/api/v1/admin/plans/Pro/rollback/1", {}, "owner"),
        (
            "POST",
            f"/api/v1/admin/subscriptions/{uuid4()}/extend",
            {"days": 14, "expected": "Pro"},
            "admin",
        ),
        (
            "POST",
            f"/api/v1/admin/subscriptions/{uuid4()}/revoke",
            {"expected": "Pro"},
            "admin",
        ),
    ],
)
def test_rbac_matrix_phase3(method: str, path: str, payload: dict | None, min_role: str):
    rank = {"viewer": 1, "support": 2, "admin": 3, "owner": 4}

    # Anonymous -> 401
    r = _client_as(None).request(method, path, json=payload)
    assert r.status_code == 401

    # Non-admin user -> 403
    r = _client_as(_make_user("user", None)).request(method, path, json=payload)
    assert r.status_code == 403

    # Lower admin roles -> 403
    for role_name, role_rank in rank.items():
        if role_rank < rank[min_role]:
            r = _client_as(_make_user("admin", role_name)).request(method, path, json=payload)
            assert r.status_code == 403


# ---------------------------------------------------------------------------
# Migration 032 AST & Security Check
# ---------------------------------------------------------------------------


def test_migration_032_ast_and_rls():
    src = MIGRATION_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src)

    revisions = {}
    funcs = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ("revision", "down_revision"):
                    revisions[target.id] = ast.literal_eval(node.value)
        elif isinstance(node, ast.FunctionDef):
            funcs.add(node.name)

    assert revisions.get("revision") == "032"
    assert revisions.get("down_revision") == "031"
    assert "upgrade" in funcs and "downgrade" in funcs
    assert "FORCE ROW LEVEL SECURITY" in src
    assert "ENABLE ROW LEVEL SECURITY" in src
    assert "REVOKE ALL ON public.plan_versions FROM PUBLIC" in src
    assert "documind.operation" not in src
    assert "DROP TABLE IF EXISTS public.plan_versions" in src
