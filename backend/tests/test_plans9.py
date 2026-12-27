"""Test platform plan administration and tenant boundaries on disposable accounts."""

import os
from datetime import date

import pytest
from app.api.v1.admin import InquiryStatus
from app.api.v1.plans import Access, Draft
from app.services.usage_service import check
from conftest import app_connection
from fastapi import HTTPException
from pydantic import ValidationError
from test_admin_users import accounts as account_fixture

accounts = account_fixture

live = pytest.mark.skipif(not os.getenv("TEST_NEON"), reason="Disposable database only")
BASE = "/api/v1/admin/"
GRANT = {"expected": "Free", "plan": "Business"}
DRAFT = {
    "price": 2500,
    "pages": 250,
    "documents": 75,
    "trial_days": 10,
    "features": ["branding"],
}


def test_models():
    for extra in [
        {"days": True},
        {"days": 366},
        {"expires": "2020-01-01"},
        {"days": 1, "expires": date.today()},
        {"role": "admin"},
    ]:
        with pytest.raises(ValidationError):
            Access(**(GRANT | extra))
    for extra in [
        {"trial_days": 0},
        {"pages": 301},
        {"documents": 1001},
        {"features": ["admin"]},
        {"price": -1},
    ]:
        with pytest.raises(ValidationError):
            Draft(**(DRAFT | extra))
    for update in [
        {},
        {"status": "Unknown"},
        {"handled": True, "status": "New"},
        {"status": "Awaiting response", "response": " "},
    ]:
        with pytest.raises(ValidationError):
            InquiryStatus(**update)
    plan = {
        "max_pages": None,
        "max_mb": 10,
        "documents_processed": 999,
        "monthly_documents": 1000,
    }
    check(plan, pages=310)
    with pytest.raises(HTTPException):
        check(plan | {"documents_processed": 1000}, pages=2)


@live
def test_access(accounts):
    c, owner, create, aid, admin = accounts
    uid, user = create()
    path = BASE + f"users/{uid}/access"
    for endpoint in ("plans", "subscriptions"):
        assert c.get(BASE + endpoint, headers=user).status_code == 403
    assert c.patch(path, json=GRANT, headers=user).status_code == 403
    assert (
        c.patch(BASE + f"users/{aid}/access", json=GRANT, headers=admin).status_code
        == 403
    )
    with app_connection() as conn:
        conn.execute("SELECT set_config('documind.uid',%s,false)", (str(uid),))
        assert conn.execute(
            "SELECT dm_access(%s,'Free','Business',null)", (uid,)
        ).fetchone() == ("forbidden",)
        assert not conn.execute(
            "SELECT * FROM dm_subscription_history(null,0)"
        ).fetchall()
    assert c.patch(path, json=GRANT | {"days": 12}, headers=admin).is_success
    assert c.patch(path, json=GRANT, headers=admin).status_code == 409
    usage = c.get("/api/v1/usage", headers=user).json()["usage"]
    assert usage["name"] == "Business" and usage["monthly_documents"] == 1000
    assert owner.execute("SELECT role FROM users WHERE id=%s", (uid,)).fetchone() == (
        "user",
    )
    assert c.patch(
        path, json={"expected": "Business", "plan": "Pro"}, headers=admin
    ).is_success
    assert c.patch(
        path, json={"expected": "Pro", "plan": "Free"}, headers=admin
    ).is_success
    rows = c.get(
        BASE + "subscriptions", params={"target": str(uid)}, headers=admin
    ).json()["items"]
    assert [r["plan"] for r in rows] == ["Pro", "Business"]
    assert all(r["status"] == "ended" for r in rows)


@live
def test_drafts_and_inquiries(accounts):
    c, owner, create, _aid, admin = accounts
    uid, user = create()
    before = owner.execute("SELECT * FROM plans ORDER BY name").fetchall()
    assert c.patch(BASE + "plans/Pro", json=DRAFT, headers=user).status_code == 403
    assert c.patch(BASE + "plans/Business", json=DRAFT, headers=admin).status_code == 422
    try:
        assert c.patch(BASE + "plans/Pro", json=DRAFT, headers=admin).is_success
        assert c.get(BASE + "plans", headers=admin).json()["items"][1] == DRAFT | {
            "plan": "Pro"
        }
        assert owner.execute("SELECT * FROM plans ORDER BY name").fetchall() == before
    finally:
        owner.execute("DELETE FROM plan_drafts WHERE plan='Pro'")
    owner.execute(
        "INSERT INTO team_inquiries(user_id,team_size,message) VALUES (%s,5,'Example inquiry')",
        (uid,),
    )
    params = {"details": True, "q": str(uid)}
    row = c.get(BASE + "inquiries", headers=admin, params=params).json()["items"][0]
    assert row["status"] == "New"
    payload = {"status": "Approved", "response": "We approved your application."}
    assert c.patch(
        BASE + "inquiries/" + row["id"], headers=admin, json=payload
    ).is_success
    assert not owner.execute(
        "SELECT 1 FROM subscriptions WHERE user_id=%s", (uid,)
    ).fetchone()
    assert (
        payload["response"]
        in owner.execute(
            "SELECT body FROM notifications WHERE user_id=%s", (uid,)
        ).fetchone()[0]
    )
